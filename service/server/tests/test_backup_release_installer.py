"""Exercise the operator transaction with temporary Linux paths only."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux operator filesystem and flock')
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def installer(tmp_path, monkeypatch):
    path = ROOT / 'deploy' / 'backup-release-ops.py'
    spec = importlib.util.spec_from_file_location('paired_release_installer', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for key in ('BIN', 'DEPLOY'):
        folder = tmp_path/key.lower()
        folder.mkdir()
        monkeypatch.setattr(module, key, folder)
    monkeypatch.setattr(module, 'LOCK', tmp_path/'lock')
    monkeypatch.setattr(module, 'DROPIN', tmp_path/'dropin')
    monkeypatch.setattr(module, 'ROOT_UID', os.getuid())
    monkeypatch.setattr(module, 'ROOT_GID', os.getgid())
    module.LOCK.touch(mode=0o600)
    module.DROPIN.write_bytes(b'synthetic loaded dropin')
    pause = module.DEPLOY/'backups-paused-by-user-v1.json'
    pause.write_text(json.dumps(dict(phase='PAUSED', dropin_sha256=module.sha(module.DROPIN.read_bytes()))))
    pause.chmod(0o600)
    identity = module.BIN/'docker_image_identity.py'
    identity.write_bytes(b'# synthetic identity library')
    monkeypatch.setattr(module, 'IDENTITY_SHA', module.sha(identity.read_bytes()))

    def output(*args):
        if args[0]=='git':
            return module.OLD + ' refs/heads/main'
        if 'DropInPaths' in args:
            return str(module.DROPIN)
        if 'GetUnit' in args:
            return '{"data":["/fixture"]}'
        if 'Conditions' in args:
            return json.dumps(dict(data=[['ConditionPathExists',False,True,str(pause),0]]))
        if 'ActiveState' in args:
            return 'inactive'
        if args[0]=='docker':
            return 'false' if args[1]=='inspect' else ''
        pytest.fail('Unexpected operator command ' + repr(args))

    monkeypatch.setattr(module, 'host_output', output)
    payload = {'ai-trader-pull': (b'# old python\n', b'# new python\n'),
               'ai-trader-deploy': (b'# old shell\n', b'# new shell\n')}
    monkeypatch.setattr(module, 'FILES', {name: (name, *map(module.sha, pair)) for name,pair in payload.items()})
    for name, pair in payload.items():
        installed = module.BIN/name
        installed.write_bytes(pair[0])
        installed.chmod(0o750 if name.endswith('pull') else 0o755)
    return module,payload,pause


def snapshot(module):
    return {name:module.protected(module.BIN/name) for name in module.FILES}


def test_install_and_explicit_revert_keep_owner_mode_and_pause(installer):
    module,payload,marker=installer
    before=snapshot(module)
    pause=marker.read_bytes()
    assert module.swap('install',payload)=='INSTALLED'
    assert snapshot(module)=={name:(pair[1],before[name][1]) for name,pair in payload.items()}
    assert module.swap('revert',payload)=='REVERTED'
    assert snapshot(module)==before and marker.read_bytes()==pause
    assert stat.S_IMODE(marker.stat().st_mode)==0o600


def test_failure_after_first_write_restores_originals(installer,monkeypatch):
    module,payload,marker=installer
    before=snapshot(module)
    pause=marker.read_bytes()
    real=module.replace_exact

    def fail_after_first(path,data,metadata):
        real(path,data,metadata)
        if path == module.BIN/'ai-trader-pull' and data==payload[path.name][1]:
            raise InterruptedError('simulated TERM after replacement')

    monkeypatch.setattr(module,'replace_exact',fail_after_first)
    with pytest.raises(InterruptedError):
        module.swap('install',payload)
    assert snapshot(module)==before and marker.read_bytes()==pause
    assert module.swap('revert',payload)=='REVERTED'


def test_abrupt_exit_leaves_receipt_for_exact_revert(installer,monkeypatch):
    module,payload,marker=installer
    before=snapshot(module)
    pause=marker.read_bytes()
    real=module.replace_exact

    def exit_after_first(path,data,metadata):
        real(path,data,metadata)
        if path == module.BIN/'ai-trader-pull' and data==payload[path.name][1]:
            os._exit(91)

    with monkeypatch.context() as patches:
        patches.setattr(module,'replace_exact',exit_after_first)
        child=os.fork()
        if child==0:
            module.swap('install',payload)
            os._exit(92)
        _, status=os.waitpid(child,0)
        assert os.waitstatus_to_exitcode(status)==91
    assert snapshot(module)['ai-trader-pull'][0]==payload['ai-trader-pull'][1]
    assert snapshot(module)['ai-trader-deploy']==before['ai-trader-deploy']
    assert module.swap('revert',payload)=='REVERTED'
    assert snapshot(module)==before and marker.read_bytes()==pause


def test_reject_unknown_baseline_and_wrong_payload(installer):
    module,payload,marker=installer
    (module.BIN/'ai-trader-deploy').write_bytes(b'foreign shell')
    before=snapshot(module)
    with pytest.raises(ValueError,match='installed_baseline_pair_mismatch'):
        module.swap('install',payload)
    bad={**payload,'ai-trader-pull': (b'wrong',payload['ai-trader-pull'][1])}
    with pytest.raises(ValueError,match='payload_version_mismatch'):
        module.swap('install',bad)
    assert snapshot(module)==before


def test_concurrent_release_prevents_install(installer):
    import fcntl
    module,payload,marker=installer
    before=snapshot(module)
    with module.LOCK.open('rb') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        with pytest.raises(BlockingIOError):
            module.swap('install',payload)
    assert snapshot(module)==before


def test_root_owned_sticky_lock_directory_is_allowed_but_plain_shared_is_refused(installer,tmp_path,monkeypatch):
    module,payload,_=installer
    parent=tmp_path/'lockdir'
    parent.mkdir()
    lock=parent/'release'
    lock.touch(mode=0o600)
    monkeypatch.setattr(module,'LOCK',lock)
    parent.chmod(0o777)
    with pytest.raises(ValueError,match='unprotected_directory'):
        module.swap('install',payload)
    parent.chmod(0o1777)
    assert module.swap('install',payload)=='INSTALLED'
    assert module.swap('revert',payload)=='REVERTED'
