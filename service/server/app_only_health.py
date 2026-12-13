"""Read only the controller's redacted publication, never a private journal.

The dedicated directory and its publisher must be commissioned independently.
A read-only mount cannot authenticate the API that serves the final response.
"""
import json
import os
import re
import stat
import sys
import time
from contextlib import contextmanager


DIRECTORY = "/run/ai-trader-health"
ENTRY = "release.json"
LIMIT = 4096
OWNER_UID = 0
RECEIPT_FIELDS = {
    "version", "phase", "build_sha", "backups_paused", "observed_at",
    "readiness_run_id", "readiness_run_attempt",
    "current_attempt_sha256", "completed_attempt_sha256",
}


def _require(valid):
    if not valid:
        raise ValueError("invalid_health_handoff")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _readonly(fd):
    return bool(os.fstatvfs(fd).f_flag & getattr(os, "ST_RDONLY", 0))


@contextmanager
def _open(path, flags, *, parent=None):
    fd = os.open(path, flags | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        info = os.fstat(fd)
        _require(info.st_uid == OWNER_UID and (info.st_mode & 0o022) == 0 and _readonly(fd))
        yield fd, info
    finally:
        os.close(fd)


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _record():
    # Reopen the directory and its current child for each request. Do not pin
    # the previous file across the publisher's same-directory atomic rename.
    with _open(DIRECTORY, os.O_DIRECTORY) as (directory, root):
        before = os.stat(ENTRY, dir_fd=directory, follow_symlinks=False)
        _require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 < before.st_size <= LIMIT)
        with _open(ENTRY, os.O_NOCTTY, parent=directory) as (fd, info):
            _require(stat.S_ISREG(info.st_mode) and _identity(before) == _identity(info))
            raw = os.read(fd, LIMIT + 1)
            _require(len(raw) == info.st_size)
            record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
            after = os.stat(ENTRY, dir_fd=directory, follow_symlinks=False)
            _require(_identity(info) == _identity(after) == _identity(os.fstat(fd)))
            _require(os.path.samestat(root, os.stat(DIRECTORY, follow_symlinks=False)))
            return record


def _hex(value, size):
    return type(value) is str and len(value) == size and re.fullmatch("[0-9a-f]+", value) is not None


def fields(mode, build, deployed):
    """Only an explicit conventional handback can omit the field while enabled."""
    try:
        _require(mode == "v1" and sys.platform == "linux")
        _require(_hex(build, 40) and _hex(deployed, 40))
        row = _record()
        _require(type(row) is dict and type(row.get("version")) is int and row["version"] == 1)
        _require(row.get("build_sha") == build)
        if set(row) == {"version", "state", "build_sha"}:
            # Never set or override either SHA. The full controller publishes
            # this mode only after independent verification of full completion.
            _require(row["state"] == "CONVENTIONAL" and build == deployed)
            return {}
        _require(set(row) == RECEIPT_FIELDS and build != deployed)
        _require(row["phase"] == "APP_COMPLETE_BACKUP_PAUSED" and row["backups_paused"] is True)
        for key in ("readiness_run_id", "readiness_run_attempt", "observed_at"):
            _require(type(row[key]) is int and 0 < row[key] < 2**63)
        _require(_hex(row["current_attempt_sha256"], 64)
                 and row["current_attempt_sha256"] == row["completed_attempt_sha256"])
        _require(0 <= time.time() - row["observed_at"] <= 60)
        return {"app_only_release": row}
    except (OSError, ValueError, RecursionError, NotImplementedError):
        # Missing, withdrawn or ambiguous evidence blocks both conclusions.
        # Never echo the file or reuse the preceding request's projection.
        return {"app_only_release": None}
