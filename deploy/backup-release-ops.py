#!/usr/bin/env python3
"""Version-bound successor to the protected backup-release install operation."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import tempfile

OLD = '84797059196cc0b9f5f3d7e2bd14d67bfea40732'
REVIEWED = '18762920b760b6e8a2c1b376f300c4345a299f46'
REPO = 'https://github.com/AviramDahan/AI-Trader.git'
FILES = {
    'ai-trader-pull': ('deploy/hetzner-pull.py',
        '7dc7b8a0ac1f867a46320cd62471d164aa91f7c93837b80ec325fe025eb4fcac',
        'e0971e9fbe91173f834cc05ec26f54f7a220f666d2b570e8ac9b785c70c269f6'),
    'ai-trader-deploy': ('deploy/hetzner-deploy.sh',
        '7dbea8651390d19afbac71e50f5a2b171e0f416328192bb1c6e78e2b46c9ca16',
        '49f525041a17371464fe1c70592a2583ae27b812eed88fdd8e8be56b18858454'),
}
IDENTITY_SHA = '8108cbff0c16c57e3179ced3c182f94601476730d30f13a8798d5af3c5abe2bb'
BIN = Path('/usr/local/sbin')
DEPLOY = Path('/opt/ai-trader-staging/deploy')
LOCK = Path('/run/lock/ai-trader-deploy.lock')
DROPIN = Path('/etc/systemd/system/ai-trader-deploy.service.d/90-backups-paused-by-user.conf')
UNIT = 'ai-trader-deploy.service'
ROOT_UID = 0
ROOT_GID = 0


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dir_protected(path, *, allow_sticky=False):
    info = path.lstat()
    writable = info.st_mode & 0o022
    sticky = allow_sticky and info.st_mode & stat.S_ISVTX
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != ROOT_UID or (writable and not sticky):
        raise ValueError('unprotected_directory')


def protected(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != ROOT_UID
                or info.st_mode & 0o022 or not 0 < info.st_size <= 256 * 1024):
            raise ValueError('unprotected_file')
        data = stream.read(info.st_size + 1)
        after = os.fstat(stream.fileno())
        linked = path.lstat()
        fingerprint = lambda x: (x.st_dev, x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns)
        if len(data) != info.st_size or not fingerprint(info) == fingerprint(after) == fingerprint(linked):
            raise ValueError('file_changed_during_read')
    return data, (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode))


def replace_exact(path, data, metadata):
    uid, group, mode = metadata
    fd, name = tempfile.mkstemp(prefix='.release-helper-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchown(stream.fileno(), uid, group)
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    if protected(path) != (data, tuple(metadata)):
        raise ValueError('installation_readback_failed')


def host_output(*args):
    return subprocess.check_output(args, timeout=12, stderr=subprocess.DEVNULL).decode().strip()


def paused_host():
    marker = DEPLOY / 'backups-paused-by-user-v1.json'
    raw, _ = protected(marker)
    guard = json.loads(raw)
    if guard.get('phase') != 'PAUSED' or sha(protected(DROPIN)[0]) != guard.get('dropin_sha256'):
        raise ValueError('backup_pause_marker_unverified')
    if str(DROPIN) not in host_output('systemctl', 'show', UNIT, '-p', 'DropInPaths', '--value').split():
        raise ValueError('backup_pause_dropin_not_loaded')
    path = json.loads(host_output('busctl', '--json=short', 'call', 'org.freedesktop.systemd1',
        '/org/freedesktop/systemd1', 'org.freedesktop.systemd1.Manager', 'GetUnit', 's', UNIT))['data'][0]
    conditions = json.loads(host_output('busctl', '--json=short', 'get-property',
        'org.freedesktop.systemd1', path, 'org.freedesktop.systemd1.Unit', 'Conditions'))['data']
    if not any(item[:4] == ['ConditionPathExists', False, True, str(marker)] for item in conditions):
        raise ValueError('effective_backup_pause_condition_unverified')
    if host_output('systemctl', 'show', UNIT, '-p', 'ActiveState', '--value') != 'inactive':
        raise ValueError('deployment_service_not_idle')
    if host_output('docker', 'inspect', '--format', '{{.State.Running}}', 'ai-trader-cloud-backup-1') != 'false':
        raise ValueError('recurring_backup_not_stopped')
    if host_output('docker', 'ps', '-q', '--filter', 'label=ai-trader.managed-backup'):
        raise ValueError('managed_backup_running')
    return sha(raw)


def validate_payload(payload):
    if set(payload) != set(FILES):
        raise ValueError('incomplete_pair')
    for name, (_, old_hash, new_hash) in FILES.items():
        before, after = payload[name]
        if sha(before) != old_hash or sha(after) != new_hash:
            raise ValueError('payload_version_mismatch')
        if name == 'ai-trader-deploy':
            subprocess.run(['bash', '-n'], input=after, check=True, capture_output=True, timeout=8)
        else:
            compile(after, name, 'exec')


def swap(mode, payload):
    """Install/revert under the shared release lock. Never runs a release."""
    import fcntl

    if mode not in ('install', 'revert'):
        raise ValueError('invalid_mode')
    validate_payload(payload)
    for directory in (BIN, DEPLOY, DROPIN.parent):
        dir_protected(directory)
    # Linux /run/lock is commonly root-owned with the sticky bit. The exact
    # root-owned lock file is checked and pinned by inode immediately below.
    dir_protected(LOCK.parent, allow_sticky=True)
    fd = os.open(LOCK, os.O_RDWR | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        actual, linked = os.fstat(lock.fileno()), LOCK.lstat()
        if (not stat.S_ISREG(linked.st_mode) or linked.st_uid != ROOT_UID or linked.st_mode & 0o022
                or (actual.st_dev, actual.st_ino) != (linked.st_dev, linked.st_ino)):
            raise ValueError('invalid_deploy_lock')
        pause = paused_host()
        if sha(protected(BIN/'docker_image_identity.py')[0]) != IDENTITY_SHA:
            raise ValueError('image_identity_helper_changed')
        receipt = DEPLOY / ('helper-install-' + REVIEWED + '.json')
        observed = {name: protected(BIN/name) for name in FILES}

        def save(phase):
            record = dict(version=1, baseline=OLD, reviewed=REVIEWED, pause_sha256=pause,
                          phase=phase, metadata=metadata)
            replace_exact(receipt, json.dumps(record, sort_keys=True).encode(), (ROOT_UID, ROOT_GID, 0o600))

        def put(index):
            for name, pair in payload.items():
                current, actual_metadata = protected(BIN/name)
                if current not in pair or actual_metadata != tuple(metadata[name]):
                    raise ValueError('installed_helper_changed')
                if current != pair[index]:
                    replace_exact(BIN/name, pair[index], metadata[name])
            if paused_host() != pause:
                raise ValueError('backup_pause_changed_during_install')
            for name, pair in payload.items():
                if protected(BIN/name) != (pair[index], tuple(metadata[name])):
                    raise ValueError('paired_readback_failed')

        if mode == 'revert':
            record = json.loads(protected(receipt)[0])
            if (record.get('version') != 1 or record.get('baseline') != OLD
                    or record.get('reviewed') != REVIEWED or record.get('pause_sha256') != pause
                    or record.get('phase') not in ('INSTALLING', 'INSTALLED', 'REVERTING', 'REVERTED')):
                raise ValueError('rollback_receipt_mismatch')
            metadata = record['metadata']
            if set(metadata) != set(FILES) or any(
                    data not in payload[name] or meta != tuple(metadata[name])
                    for name, (data, meta) in observed.items()):
                raise ValueError('rollback_observed_pair_mismatch')
            save('REVERTING')
            put(0)
            save('REVERTED')
            return 'REVERTED'

        if host_output('git', 'ls-remote', REPO, 'refs/heads/main').split()[0] != OLD:
            raise ValueError('installer_baseline_main_changed')
        metadata = {name: meta for name, (_, meta) in observed.items()}
        if any(data != payload[name][0] for name, (data, _) in observed.items()):
            raise ValueError('installed_baseline_pair_mismatch')
        if receipt.exists() or receipt.is_symlink():
            record = json.loads(protected(receipt)[0])
            if (record.get('phase') != 'REVERTED' or record.get('baseline') != OLD
                    or record.get('reviewed') != REVIEWED or record.get('pause_sha256') != pause
                    or record.get('metadata') != json.loads(json.dumps(metadata))):
                raise ValueError('previous_install_requires_explicit_revert')
        save('INSTALLING')
        try:
            put(1)
            save('INSTALLED')
        except BaseException:
            # The durable receipt also permits an explicit revert after a kill
            # or machine restart, when this handler cannot run.
            put(0)
            save('REVERTED')
            raise
        return 'INSTALLED'


def client():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('install', 'revert'))
    parser.add_argument('--ref', required=True, choices=(REVIEWED,))
    parser.add_argument('--staging-dir', required=True, type=Path)
    args = parser.parse_args()
    bundle = {}
    for name, (path, _, _) in FILES.items():
        bundle[name] = [base64.b64encode(subprocess.check_output(
            ['git', 'show', ref+':'+path], timeout=15)).decode() for ref in (OLD, args.ref)]
    source = '__host_request__ = ' + repr((args.mode, bundle)) + '\n' + Path(__file__).read_text(encoding='utf8')
    ssh = ['ssh', '-T', '-i', str(args.staging_dir/'id_ed25519'),
           '-o', 'UserKnownHostsFile='+str(args.staging_dir/'known_hosts'),
           '-o', 'StrictHostKeyChecking=yes', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15',
           '-o', 'ServerAliveInterval=8', '-o', 'ServerAliveCountMax=2', 'trader@2.28.100.77', 'sudo -n python3 -']
    result = subprocess.run(ssh, input=source.encode('utf8'), capture_output=True, timeout=150)
    if result.returncode:
        raise SystemExit('Protected operator operation failed. Verify the paired receipt before any retry.')
    print(result.stdout.decode().strip())


def host(request):
    def interrupted(signum, frame):
        raise InterruptedError('installer_interrupted')

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    mode, bundle = request
    decoded = {name: tuple(base64.b64decode(value, validate=True) for value in pair)
               for name, pair in bundle.items()}
    print(json.dumps(dict(state=swap(mode, decoded), reviewed=REVIEWED, backup_pause_preserved=True)))


if __name__ == '__main__':
    if '__host_request__' in globals():
        host(__host_request__)
    else:
        client()
