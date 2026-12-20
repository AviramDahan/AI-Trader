"""Release coordination regressions; no server, Docker, provider or real backup."""
import importlib.util
from contextlib import nullcontext
import io
import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[3]
SHA = 'a' * 40


def load_file(path, name, monkeypatch):
    if sys.platform == 'win32':
        monkeypatch.setitem(sys.modules, 'fcntl', SimpleNamespace(
            LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda *a: None))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pull_lock_busy_is_retriable_not_a_permanent_failed_release(tmp_path, monkeypatch):
    release = load_file(ROOT / 'deploy/hetzner-pull.py', '_isolated_release_pull', monkeypatch)
    monkeypatch.setattr(release, 'ROOT', tmp_path)
    if hasattr(release, 'deployment_lock'):
        monkeypatch.setattr(release, 'deployment_lock', lambda: nullcontext(9))
        monkeypatch.setattr(release, 'launch_deploy', lambda *a: 75)
    monkeypatch.setattr(release.subprocess, 'check_output', lambda *a, **k: SHA + '\trefs/heads/main\n')
    checks = {'workflow_runs': [dict(head_sha=SHA, head_branch='main', event='push',
        head_repository={'full_name': release.REPO}, name=name, conclusion='success')
        for name in ('CI', 'Cloud readiness (no deployment)')]}
    monkeypatch.setattr(release.urllib.request, 'urlopen', lambda *a, **k:
        io.BytesIO(json.dumps(checks).encode()))
    monkeypatch.setattr(release.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=75))
    with pytest.raises(SystemExit) as exit_value:
        release.main()
    assert exit_value.value.code == 75
    assert not (tmp_path / 'failed-release').exists(), 'temporary contention must not latch source failure'


def test_backup_contention_once_is_busy_without_publishing_backup_failure(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, 'recovery_state', SimpleNamespace())
    backup = load_file(ROOT / 'service/server/recovery_backup.py', '_isolated_release_backup', monkeypatch)
    statuses = []
    monkeypatch.setitem(sys.modules, 'scanner_engine', SimpleNamespace(
        set_service_status=lambda *a, **k: statuses.append((a, k))))
    monkeypatch.setattr(sys, 'argv', ['recovery_backup.py', '--once', '--predeploy'])
    def busy(*a, **k):
        raise getattr(backup, 'BackupBusy', BlockingIOError)('synthetic valid writer owns lock')
    monkeypatch.setattr(backup, 'backup', busy)
    with pytest.raises(SystemExit) as exit_value:
        backup.main()
    assert exit_value.value.code == 75
    assert statuses == [], 'contention is not an unsuccessful encrypted backup'
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]['backup'] == 'busy'


def test_versioned_unit_covers_known_two_cold_backups_and_rollback():
    # Actual dated failure: 1200s unit versus two ~660s backups alone, before
    # build/start/rollback. This verifies a checked-in reviewed unit replaces
    # that insufficient whole-operation bound; never sleeps for twenty minutes.
    unit = (ROOT / 'deploy/systemd/ai-trader-deploy.service').read_text()
    values = dict(line.split('=', 1) for line in unit.splitlines() if '=' in line)
    assert values['KillMode'] == 'mixed'
    assert values['TimeoutStartSec'] != '1200'
    assert values['TimeoutStopSec'] != '90'
    assert int(values['TimeoutStartSec']) >= 3600 + 1200
    assert int(values['TimeoutStopSec']) >= 1200
    assert 'ExecStart=/usr/local/sbin/ai-trader-pull' in unit


def backup_module(monkeypatch):
    monkeypatch.setitem(sys.modules, 'recovery_state', SimpleNamespace())
    return load_file(ROOT / 'service/server/recovery_backup.py', '_isolated_lock_backup', monkeypatch)


def test_backup_lock_wait_is_bounded_and_never_truncates_or_overwrites_status(tmp_path, monkeypatch):
    backup = backup_module(monkeypatch)
    clock = [0.0]
    calls = []
    def blocked(*a):
        calls.append(True)
        raise BlockingIOError()
    monkeypatch.setattr(backup.fcntl, 'flock', blocked)
    monkeypatch.setattr(backup.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(backup.time, 'sleep', lambda delay: clock.__setitem__(0, clock[0] + delay))
    monkeypatch.setattr(backup.requests, 'get', lambda *a, **k: pytest.fail('busy must do zero provider IO'))
    work = tmp_path / 'repository'
    (tmp_path / 'backup.lock').write_text('existing owner metadata')
    (tmp_path / 'status.json').write_text('{"previous_success":true}')
    monkeypatch.setenv('RECOVERY_WORKDIR', str(work))
    monkeypatch.setenv('RECOVERY_GITHUB_REPO', 'synthetic/not-contacted')
    with pytest.raises(backup.BackupBusy):
        backup.backup(True, lock_wait_seconds=2)
    assert clock[0] == 2 and len(calls) == 9
    assert (tmp_path / 'backup.lock').read_text() == 'existing owner metadata'
    assert (tmp_path / 'status.json').read_text() == '{"previous_success":true}'


def test_backup_lock_can_be_obtained_after_valid_writer_finishes(monkeypatch):
    backup = backup_module(monkeypatch)
    clock, calls = [0.0], []
    def eventually(*a):
        calls.append(True)
        if len(calls) <= 2:
            raise BlockingIOError()
    monkeypatch.setattr(backup.fcntl, 'flock', eventually)
    monkeypatch.setattr(backup.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(backup.time, 'sleep', lambda delay: clock.__setitem__(0, clock[0] + delay))
    backup.acquire_backup_lock(object(), 2)
    assert len(calls) == 3 and clock[0] == 0.5


@pytest.mark.parametrize('wait', [-1, 901, True, 0.25])
def test_backup_lock_invalid_wait_fails_before_any_lock_or_provider_call(monkeypatch, wait):
    backup = backup_module(monkeypatch)
    monkeypatch.setattr(backup.fcntl, 'flock', lambda *a: pytest.fail('invalid wait touched lock'))
    with pytest.raises(ValueError, match='invalid_backup_lock_wait'):
        backup.acquire_backup_lock(object(), wait)


def test_docker_nanosecond_utc_clock_is_accepted_without_future_rounding(monkeypatch):
    release = load_file(ROOT / 'deploy/hetzner-pull.py', '_clock_release', monkeypatch)
    assert release.aware('2026-10-19T09:30:00.123456789Z').microsecond == 123456
    with pytest.raises(ValueError, match='backup_proof_clock_invalid'):
        release.aware('2026-10-19T09:30:00')


@pytest.mark.parametrize('old_formats,old_execution,passes', [
    (list(range(1, 10)), 'independent_entry_execution_v1', True),
    (list(range(1, 7)), 'independent_entry_execution_v1', False),
    (list(range(1, 10)), 'unknown', False),
])
def test_actual_old_binary_not_schema_or_last_release_marker_controls_rollback(monkeypatch, old_formats, old_execution, passes):
    release = load_file(ROOT / 'deploy/hetzner-pull.py', '_rollback_capability_release', monkeypatch)
    old, new = 'sha256:' + '1' * 64, 'sha256:' + '2' * 64
    caps = dict(snapshot_formats=list(range(1, 10)), audit_version='entry_discovery_v1',
        execution_version='independent_entry_execution_v1', emergency_entry_version='paper_entry_emergency_v1')
    monkeypatch.setattr(release, 'inspect', lambda kind, image:
        {'Id': image, 'Config': {'Env': ['BUILD_SHA=' + (SHA if image == new else 'b' * 40)]}})
    monkeypatch.setattr(release, 'image_identity', lambda image, sha=None: dict(build_sha=SHA if image == new else 'b' * 40))
    monkeypatch.setattr(release, 'verify_role', lambda *a, **k: True)
    commands = []
    def synthetic(command, *a, **k):
        commands.append(command)
        image = command[-3]
        value = dict(caps)
        if image == old:
            value.update(snapshot_formats=old_formats, execution_version=old_execution)
        return json.dumps({'build_sha': SHA if image == new else 'b' * 40, 'capabilities': value}).encode()
    monkeypatch.setattr(release, 'run', synthetic)
    if passes:
        release.check_rollback(SHA, old, new)
    else:
        with pytest.raises(ValueError, match='actual_previous_image_not_compatible'):
            release.check_rollback(SHA, old, new)
    assert len(commands) == 2
    assert all(command[command.index('--network') + 1] == 'none' and '--read-only' in command for command in commands)

@pytest.mark.skipif(sys.platform == 'win32', reason='Durable journal requires Linux directory fsync')
@pytest.mark.parametrize('paused', [False, True])
def test_release_journal_pins_recurring_backup_policy(tmp_path, monkeypatch, paused):
    release = load_file(ROOT / 'deploy/hetzner-pull.py', '_backup_policy_release', monkeypatch)
    monkeypatch.setattr(release, 'ROOT', tmp_path)
    monkeypatch.setattr(release, 'WORK_PARENT', tmp_path)
    monkeypatch.setattr(release, 'protected_bytes', lambda path, limit: path.read_bytes())
    image = 'sha256:' + 'f' * 64
    monkeypatch.setattr(release, 'image_identity', lambda *args: {'runnable_ref': image})
    monkeypatch.setattr(release, 'canonical_identity', lambda value: value)
    monkeypatch.setattr(release, 'runtime_identity', lambda row: {'runnable_ref': row['Image']})
    backup = dict(Id='1' * 64, Image='sha256:' + 'b' * 64,
                  Config={'Labels': {'com.docker.compose.project': 'ai-trader-cloud',
                                     'com.docker.compose.service': 'backup'}},
                  State=dict(Running=False, Restarting=False, Paused=False, Status='exited'))
    monkeypatch.setattr(release, 'inspect', lambda kind, name: backup if name.endswith('-backup-1') else {})
    verified = []

    def verify(row, value, *, require_healthy):
        assert require_healthy is True
        verified.append(row is backup)

    monkeypatch.setattr(release.identity, 'verify_container', verify)
    marker = tmp_path / release.BACKUP_PAUSE_MARKER
    if paused:
        marker.write_text('{"phase":"PAUSED"}')
        with pytest.raises(ValueError, match='explicit_matching_backup_policy_required'):
            release.journal_begin(SHA, image)
    attempt = release.journal_begin(SHA, image, paused)
    assert release.verify_backup_policy(attempt) is paused
    assert verified == [False] * 4 + ([] if paused else [True])
    if paused:
        assert attempt['backup_pause']['identity']['runnable_ref'] == backup['Image']
        backup['State']['Running'] = True
        with pytest.raises(ValueError, match='recurring_backup_pause_not_verified'):
            release.verify_backup_policy(attempt)
        backup['State']['Running'] = False
        backup['Id'] = '2' * 64
        with pytest.raises(ValueError, match='release_backup_policy_changed'):
            release.verify_backup_policy(attempt)
    else:
        marker.write_text('{"phase":"PAUSED"}')
        with pytest.raises(ValueError, match='release_backup_policy_changed'):
            release.verify_backup_policy(attempt)


@pytest.mark.skipif(sys.platform == 'win32', reason='Durable journal requires Linux directory fsync')
@pytest.mark.parametrize('change', ['none', 'stale', 'other_image', 'other_request', 'modified'])
def test_paused_release_rechecks_exact_backup_at_writer_boundary(tmp_path, monkeypatch, change):
    from datetime import datetime, timedelta, timezone

    release = load_file(ROOT / 'deploy/hetzner-pull.py', '_delivery_proof_release', monkeypatch)
    monkeypatch.setattr(release, 'ROOT', tmp_path)
    monkeypatch.setattr(release, 'protected_bytes', lambda path, limit: path.read_bytes())
    monkeypatch.setattr(release, 'backup_pause_proof', lambda: {'test': 'paused'})
    monkeypatch.setattr(release, 'image_identity', lambda image, sha: {'test': image})
    attempt = '1' * 32
    image = 'sha256:' + 'f' * 64
    now = datetime.now(timezone.utc)
    stamp = lambda seconds: (now - timedelta(seconds=seconds)).isoformat()
    journal = tmp_path / 'deployment-attempt.json'
    journal.write_text(json.dumps(dict(attempt_id=attempt, sha=SHA, backup_pause={'test': 'paused'},
        started_at=stamp(4000), new_image=image, phase='PREDEPLOY_PENDING')))
    requests = tmp_path / 'backup-requests'
    requests.mkdir()
    record_path = requests / (attempt + '.json')
    record = dict(state='VERIFIED_COMPLETE', requested_at=stamp(3990),
        spec={**release.backup_spec(SHA, image, attempt), 'image_identity': {'test': image}},
        proof=dict(snapshot_id='a' * 64, recovery_format=7, managed_request=dict(
            request_id=attempt, build_sha=SHA, predeploy=True, remote_commit='b' * 40,
            started_at=stamp(3980), finished_at=stamp(1))))
    record_path.write_text(json.dumps(record))
    release.journal_update(SHA, attempt, 'PREDEPLOY_VERIFIED', image)
    if change == 'stale':
        record['proof']['managed_request']['finished_at'] = stamp(1801)
    elif change == 'other_image':
        record['spec']['image_id'] = 'sha256:' + 'a' * 64
    elif change == 'other_request':
        record['proof']['managed_request']['request_id'] = '2' * 32
    elif change == 'modified':
        record['proof']['managed_request']['remote_commit'] = 'c' * 40
    record_path.write_text(json.dumps(record))
    if change == 'none':
        release.journal_update(SHA, attempt, 'REPLACING', image)
        assert json.loads(journal.read_text())['phase'] == 'REPLACING'
    else:
        with pytest.raises(ValueError, match='release_managed_backup_'):
            release.journal_update(SHA, attempt, 'REPLACING', image)
        assert json.loads(journal.read_text())['phase'] == 'PREDEPLOY_VERIFIED'


@pytest.mark.parametrize('requested,problem', [
    (None, 'explicit_matching_backup_policy_required'),
    ('b' * 40, 'paused_release_main_changed'),
])
def test_paused_release_requires_explicit_matching_sha(monkeypatch, requested, problem):
    release = load_file(ROOT / 'deploy/hetzner-pull.py', '_paused_poll_gate', monkeypatch)
    monkeypatch.setattr(release, 'backup_pause_proof', lambda: {'mock': True})
    monkeypatch.setattr(release.subprocess, 'check_output', lambda *a, **kw: f'{SHA} refs/heads/main')
    monkeypatch.setattr(release.urllib.request, 'urlopen', lambda *a, **kw: pytest.fail('must stop before CI lookup'))
    monkeypatch.setattr(release, 'launch_deploy', lambda *a: pytest.fail('cannot start deployment'))
    with pytest.raises(ValueError, match=problem):
        release.poll(9, paused_sha=requested)


@pytest.mark.skipif(sys.platform != 'linux' or not shutil.which('bash'), reason='Linux deployment shell')
@pytest.mark.parametrize('paused', [True, False, 'news'])
@pytest.mark.parametrize('failure', ['', 'backup', 'post_switch', 'drain'])
def test_release_shell_preserves_backup_mode(tmp_path, paused, failure):
    """Run the real deployment entry point against disposable command shims."""
    news = paused == 'news'
    paused = bool(paused)
    bin_path = tmp_path / 'bin'
    work = tmp_path / 'work'
    deploy = tmp_path / 'deploy'
    for path in (bin_path, work, deploy):
        path.mkdir()
    (deploy / 'compose.yml').write_text('original')
    source = work / 'source' / 'deploy'
    source.mkdir(parents=True)
    (source / 'compose.yml').write_text('candidate')
    journal = tmp_path / 'calls'
    switch = tmp_path / 'switched'
    old, new = 'sha256:' + 'b' * 64, 'sha256:' + 'c' * 64
    program = bin_path / 'command'
    program.write_text('#!' + sys.executable + '\n' + f"""
import sys
from pathlib import Path
name=Path(sys.argv[0]).name
args=sys.argv[1:]
first=args[0]
with open({str(journal)!r}, 'a') as stream:
    print(name, *args, file=stream)
if name == 'git':
    print({SHA!r}, 'refs/heads/main', sep='\\t')
elif name == 'controller':
    if first == '--resolve-running':
        print({old!r})
    elif first == '--journal-begin':
        assert ('--preserve-backup-pause' in args) == {paused!r}
        print('1'*32, {str(work)!r}, {old!r}, {new!r}, 'STARTED', sep='\\t')
    elif first == '--verify-backup-policy':
        print({('paused' if paused else 'active')!r})
    elif first == '--journal-update' and 'CODE_ONLY_VERIFIED' in args and {failure!r} == 'backup':
        sys.exit(67)
    elif first == '--backup-only' and {failure!r} == 'backup':
        sys.exit(67)
    elif first == '--stop-backup-idle' and {failure!r} == 'drain' and not Path({str(switch)!r}).exists():
        sys.exit(67)
elif name == 'curl' and {failure!r} == 'post_switch':
    sys.exit(67)
elif name == 'docker':
    if first == 'inspect':
        print('false')
    if first == 'compose' and 'migrate' in args:
        Path({str(switch)!r}).touch()
""")
    program.chmod(0o755)
    for name in ('controller', 'docker', 'git', 'curl'):
        (bin_path / name).symlink_to(program)
    script = tmp_path / 'deploy.sh'
    script.write_text((ROOT / 'deploy/hetzner-deploy.sh').read_text().replace(
        'root=/opt/ai-trader-staging', 'root=' + shlex.quote(str(tmp_path))).replace(
        'controller=/usr/local/sbin/ai-trader-pull', 'controller=' + shlex.quote(str(bin_path/'controller'))).replace(
        'lock=/run/lock/ai-trader-deploy.lock', 'lock=' + shlex.quote(str(tmp_path/'release.lock'))))
    env = dict(os.environ, PATH=str(bin_path) + os.pathsep + os.environ['PATH'])
    env.pop('AI_TRADER_DEPLOY_LOCK_FD', None)
    args = ['bash', str(script), SHA]
    if paused:
        args.append('--news-code-only' if news else '--preserve-backup-pause')
    result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=15)
    calls = journal.read_text().splitlines()
    assert sum(line.startswith('controller --backup-only ') for line in calls) == int(not news)
    if news:
        assert not any('PREDEPLOY_VERIFIED' in line or ' migrate' in line for line in calls)
        assert any('--phase CODE_ONLY_VERIFIED' in line for line in calls)
        if failure == 'post_switch':
            assert any('docker tag ' + old in line for line in calls)
    starts = [line for line in calls if line.startswith('docker start ') or
              (line.startswith('docker compose ') and ' up ' in line and line.endswith(' backup'))]
    expected = 0 if paused or failure == 'backup' else 2 if failure == 'post_switch' else 1
    assert len(starts) == expected, (result.stdout, result.stderr, calls)
    assert any(line.startswith('controller --commit-release ') for line in calls) == (not failure)
    assert any('--phase ROLLED_BACK' in line for line in calls) == (failure in ('post_switch', 'drain'))
    assert (deploy / 'compose.yml').read_text() == ('original' if failure or news else 'candidate')
    assert (result.returncode == 0) == (not failure), (result.stdout, result.stderr)


@pytest.mark.parametrize('bad', ['', 'tree', 'parent', 'new_main', 'ci', 'rollback', 'compose',
                                  'pause', 'order', 'health', 'certificate', 'backup_phase'])
def test_reviewed_news_boundary(tmp_path, monkeypatch, bad):
    mod = load_file(ROOT/'deploy/hetzner-pull.py', '_news', monkeypatch)
    monkeypatch.setattr(mod, 'ROOT', tmp_path)
    if sys.platform == 'win32':
        monkeypatch.setattr(mod, 'atomic_json', lambda p, v: p.write_text(json.dumps(v)))
    old, new = 'sha256:' + 'b'*64, 'sha256:' + 'c'*64
    state = dict(old_image=old, new_image=new, sha=SHA, attempt_id='a'*32, work=str(tmp_path),
                 phase='PREDEPLOY_PENDING', news_tree=mod.NEWS_TREE, rollback_image=old,
                 rollback_mode='ACTUAL_PREVIOUS', rollback_identity=old, backup_pause={'paused': True})
    journal = tmp_path/'deployment-attempt.json'
    journal.write_text(json.dumps(state))
    monkeypatch.setattr(mod, 'backup_pause_proof', lambda: state['backup_pause'])
    monkeypatch.setattr(mod, 'canonical_identity', lambda val: val)
    monkeypatch.setattr(mod, 'image_identity', lambda image, sha: image)
    monkeypatch.setattr(mod, 'healthy_roles', lambda *args: bad != 'health')
    monkeypatch.setattr(mod, 'exact_checks', lambda sha: bad != 'ci')
    monkeypatch.setattr(mod, 'news_compose_digest', lambda: '' if bad == 'compose' else mod.NEWS_COMPOSE)

    def fake_git(args):
        if args[1] == 'ls-remote':
            return b'b'*40 if bad == 'new_main' else SHA.encode()
        tree = SHA if bad == 'tree' else mod.NEWS_TREE
        base = SHA if bad == 'parent' else mod.NEWS_BASE
        return f'tree {tree}\nparent {base}\nparent {mod.NEWS_HEAD}\n\nmessage'.encode()

    monkeypatch.setattr(mod, 'run', fake_git)

    def advance():
        if bad == 'certificate':
            (tmp_path/mod.COMPATIBLE_CERTIFICATE).touch()
        if bad != 'order':
            mod.journal_update(SHA, 'a'*32, 'PREDEPLOY_VERIFIED' if bad == 'backup_phase'
                               else 'CODE_ONLY_VERIFIED', new)
        mod.journal_update(SHA, 'a'*32, 'DRAIN_PENDING', new)
        if bad == 'pause':
            monkeypatch.setattr(mod, 'backup_pause_proof', lambda: None)
        if bad == 'rollback':
            monkeypatch.setattr(mod, 'image_identity', lambda *args: 'changed')
        mod.journal_update(SHA, 'a'*32, 'REPLACING', new)

    if bad:
        with pytest.raises(ValueError):
            advance()
        assert json.loads(journal.read_text())['phase'] != 'REPLACING'
    else:
        advance()
        record = json.loads(journal.read_text())
        assert record['phase'] == 'REPLACING'
        assert 'verified_backup_record_sha256' not in record


@pytest.mark.parametrize('case', ['switched', 'untouched', 'unhealthy', 'foreign'])
def test_news_rollback_metadata(tmp_path, monkeypatch, case):
    mod = load_file(ROOT/'deploy/hetzner-pull.py', '_rollback', monkeypatch)
    old, new, prior = ['sha256:' + c*64 for c in 'bcd']
    before = [mod.NEWS_BASE, old, prior]
    now = [SHA, new, old]
    seen = before if case == 'untouched' else [SHA, new, prior] if case == 'foreign' else now
    writes = []
    monkeypatch.setattr(mod, 'verify_backup_policy', lambda value: True)
    monkeypatch.setattr(mod, 'healthy_roles', lambda *args: case != 'unhealthy')
    monkeypatch.setattr(mod, 'protected_bytes', lambda *args: '\n'.join(seen).encode())
    monkeypatch.setattr(mod, 'atomic', lambda path, raw: writes.append(raw.decode().splitlines()))
    state = dict(old_image=old, new_image=new, prior_rollback=prior, sha=SHA,
                 phase='ROLLING_BACK', news_tree=mod.NEWS_TREE)
    if case in ('foreign', 'unhealthy'):
        with pytest.raises(ValueError):
            mod.news_boundary(state, 'ROLLED_BACK')
    else:
        mod.news_boundary(state, 'ROLLED_BACK')
    assert writes == ([before] if case == 'switched' else [])


@pytest.mark.skipif(sys.platform != 'linux' or not shutil.which('git'), reason='Linux source archive')
def test_news_git_archive_preserves_server_path(tmp_path):
    script = (ROOT/'deploy/hetzner-deploy.sh').read_text()
    archive = next(line for line in script.splitlines() if ' archive --format=' in line)
    extract = next(line for line in script.splitlines() if ' tar xzf ' in line)
    repo = tmp_path/'fixture'
    repo.mkdir()
    module = repo/'service/server/cloud_runtime.py'
    module.parent.mkdir(parents=True)
    module.write_text('SCHEMA_VERSION = 7')
    subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
    subprocess.run(['git', 'add', 'service'], cwd=repo, check=True)
    tree = subprocess.check_output(['git', 'write-tree'], cwd=repo, text=True).strip()
    (tmp_path/'source').mkdir()
    subprocess.run(['bash', '-ec', 'bounded() { shift; "$@"; }\nreview=(git)\nwork=$1\nsha=$2\n'
                    + archive + '\n' + extract, 'fixture', str(tmp_path), tree], cwd=repo, check=True)
    assert (tmp_path/'source/service/server/cloud_runtime.py').read_bytes() == module.read_bytes()
