"""Synthetic admission boundary: real lock/atomic writes, no live GitHub or Docker."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import ssl
import stat
from types import SimpleNamespace

import pytest

from deploy import app_only_admission as admission


pytestmark = pytest.mark.skipif(os.name == "nt", reason="requires native deployment flock")
ROOT = Path(__file__).resolve().parents[3]
SHA = "a" * 40
IMAGE = "sha256:" + "b" * 64
RUN_ID = 49000000001
NOW = 1800000000


class TestLockPath:
    """Only root ownership is synthetic. Use the real device, inode and flock."""
    __test__ = False

    def __init__(self, path):
        self.path = path

    def __fspath__(self):
        return str(self.path)

    def lstat(self):
        st = self.path.lstat()
        return SimpleNamespace(st_mode=st.st_mode, st_dev=st.st_dev, st_ino=st.st_ino, st_uid=0)


@pytest.fixture
def case(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("admission_pull", ROOT / "deploy/hetzner-pull.py")
    pull = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pull)
    pull.ROOT, pull.LOCK = tmp_path, TestLockPath(tmp_path / "lock")
    monkeypatch.delenv("AI_TRADER_DEPLOY_LOCK_FD", raising=False)
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("real network"))
    monkeypatch.setattr(admission, "time", SimpleNamespace(time=lambda: NOW))

    def protected(path, maximum):
        # Unprivileged fixture stands in for the existing root-only read routine.
        assert path == tmp_path / "app-only-admission-v1.json"
        assert not path.is_symlink() and stat.S_IMODE(path.stat().st_mode) == 0o600
        assert 0 < path.stat().st_size <= maximum
        return path.read_bytes()

    pull.protected_bytes = protected
    repo = dict(full_name="AviramDahan/AI-Trader")
    run = dict(id=RUN_ID, workflow_id=367604446, run_attempt=2, path=".github/workflows/cloud-readiness.yml",
               name="Cloud readiness (no deployment)", repository=repo, head_repository=repo,
               head_sha=SHA, head_branch="main", event="push", status="completed", conclusion="success")
    pins = dict(build_sha=SHA, tree="c" * 40, candidate_image=IMAGE, previous_image="sha256:" + "d" * 64,
                ci_and_readiness={"CI": RUN_ID - 1, "Cloud readiness (no deployment)": RUN_ID},
                readiness_run_id=RUN_ID, readiness_run_attempt=2)
    fixture = SimpleNamespace(pull=pull, pins=pins, run=run, status=200, raw=None, calls=[], closed=[])

    class GitHub:
        def __init__(self, host, *, timeout, context):
            assert host == "api.github.com" and timeout == 10
            assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED

        def request(self, method, path, headers):
            assert method == "GET" and path == f"/repos/AviramDahan/AI-Trader/actions/runs/{RUN_ID}"
            assert set(headers) == {"User-Agent", "Cache-Control"}
            with pytest.raises(pull.Busy), pull.deployment_lock():
                pytest.fail("lookup must run under the existing deployment lock")
            fixture.calls.append(path)

        def getresponse(self):
            self.status = fixture.status
            return self

        def read(self, size):
            assert size == admission.MAX_BYTES + 1
            return fixture.raw if fixture.raw is not None else json.dumps(run).encode()

        def close(self):
            fixture.closed.append(True)

    monkeypatch.setattr(admission, "HTTPSConnection", GitHub)
    return fixture


def evidence(pins, ticket):
    terminal = dict(phase=admission.PHASE, completed_at=NOW,
                    **{k: pins[k] for k in admission.SOURCE}, **ticket)
    current = dict(phase=admission.PHASE, sha=SHA, image_id=IMAGE, readiness_run_id=RUN_ID,
                   observed_at=NOW, operator_checks_verified=True, backups_paused=True,
                   candidate_verified=True, failed_or_superseded=False,
                   healthy_role_images=dict.fromkeys(("api", "monitor", "scanner", "telegram"), IMAGE),
                   **ticket)
    return current, terminal


def test_fresh_ticket_persists_across_locked_readback_and_only_projection_leaves(case):
    with admission.locked(case.pull) as session:
        ticket = session.begin(case.pins)
        assert len(ticket["attempt_id"]) == 32
    with pytest.raises(ValueError):
        session.invalidate()
    with admission.locked(case.pull) as reader:
        receipt = reader.receipt(*evidence(case.pins, ticket))
    assert receipt["readiness_run_id"] == RUN_ID and receipt["readiness_run_attempt"] == 2
    assert receipt["phase"] == admission.PHASE
    assert ticket["attempt_id"] not in json.dumps(receipt) and IMAGE not in json.dumps(receipt)
    assert len(case.calls) == len(case.closed) == 2


@pytest.mark.parametrize("runs", [
    pytest.param({"CI": RUN_ID, "Cloud readiness (no deployment)": RUN_ID - 1}, id="swapped"),
    pytest.param({"CI": RUN_ID - 1, "readiness": RUN_ID}, id="unrecognized-key"),
    pytest.param({"CI": RUN_ID, "Cloud readiness (no deployment)": RUN_ID}, id="duplicate"),
])
def test_misbound_readiness_pin_revokes_old_receipt_before_lookup(case, runs):
    with admission.locked(case.pull) as session:
        old = evidence(case.pins, session.begin(case.pins))
        with pytest.raises(ValueError):
            session.begin(dict(case.pins, ci_and_readiness=runs))
        with pytest.raises(ValueError):
            session.receipt(*old)
    assert len(case.calls) == 1  # Only the valid admission reached the mock.


def test_same_run_rerun_between_admission_and_completion_rejected(case):
    with admission.locked(case.pull) as session:
        ticket = session.begin(case.pins)
        case.run["run_attempt"] += 1
        with pytest.raises(ValueError):
            session.receipt(*evidence(case.pins, ticket))
        assert len(case.calls) == 2


def test_later_same_sha_attempt_supersedes_old_per_version_journal(case):
    with admission.locked(case.pull) as session:
        old = session.begin(case.pins)
        new = session.begin(case.pins)
        assert old["attempt_id"] != new["attempt_id"]
        with pytest.raises(ValueError):
            session.receipt(*evidence(case.pins, old))
        assert session.receipt(*evidence(case.pins, new))["phase"] == admission.PHASE


def test_failed_new_admission_cannot_resurrect_an_earlier_completion(case):
    with admission.locked(case.pull) as session:
        old = session.begin(case.pins)
        case.status = 503
        with pytest.raises(ValueError):
            session.begin(case.pins)
        case.status = 200
        with pytest.raises(ValueError):
            session.receipt(*evidence(case.pins, old))


def test_exception_after_admission_revokes_before_unlock(case):
    with pytest.raises(RuntimeError), admission.locked(case.pull) as session:
        ticket = session.begin(case.pins)
        raise RuntimeError("synthetic interrupted replacement")
    with admission.locked(case.pull) as reader, pytest.raises(ValueError):
        reader.receipt(*evidence(case.pins, ticket))


@pytest.mark.parametrize("key", ["attempt_id", "readiness_run_attempt"])
def test_legacy_journal_never_acquires_missing_binding(case, key):
    with admission.locked(case.pull) as session:
        current, terminal = evidence(case.pins, session.begin(case.pins))
        del terminal[key]
        with pytest.raises((ValueError, KeyError)):
            session.receipt(current, terminal)
        assert key not in terminal


@pytest.mark.parametrize("phase", ["ROLLING_BACK", "ROLLED_BACK", "FAILED"])
def test_rollback_and_failure_leave_a_durable_tombstone(case, phase):
    with admission.locked(case.pull) as session:
        current, terminal = evidence(case.pins, session.begin(case.pins))
        with pytest.raises(ValueError):
            session.receipt(current, dict(terminal, phase=phase))
    with admission.locked(case.pull) as reader, pytest.raises(ValueError):
        reader.receipt(current, terminal)


@pytest.mark.parametrize(("field", "value"), [
    ("run_attempt", 1), ("run_attempt", True), ("id", RUN_ID + 1), ("workflow_id", 123),
    ("path", ".github/workflows/ci.yml"), ("event", "pull_request"), ("head_sha", "f" * 40),
    ("head_branch", "other"), ("status", "in_progress"), ("conclusion", "failure"),
    ("head_repository", {"full_name": "other/repo"}), ("repository", None),
])
def test_unverified_github_source_never_binds(case, field, value):
    case.run[field] = value
    with admission.locked(case.pull) as session, pytest.raises(ValueError):
        session.begin(case.pins)
    assert len(case.closed) == 1


@pytest.mark.parametrize("problem", ["redirect", "duplicate", "oversize", "missing_pin"])
def test_unusable_evidence_fails_closed(case, problem):
    if problem == "redirect":
        case.status = 302
    elif problem == "duplicate":
        case.raw = b'{"run_attempt":1,' + json.dumps(case.run).encode()[1:]
    elif problem == "oversize":
        case.raw = b"x" * (admission.MAX_BYTES + 1)
    else:
        del case.pins["readiness_run_attempt"]
    with admission.locked(case.pull) as session, pytest.raises((ValueError, KeyError)):
        session.begin(case.pins)
    assert len(case.closed) == (0 if problem == "missing_pin" else 1)


@pytest.mark.parametrize("field", ["tree", "candidate_image", "previous_image", "ci_and_readiness"])
def test_terminal_release_identity_must_match_the_frozen_approval(case, field):
    with admission.locked(case.pull) as session:
        current, terminal = evidence(case.pins, session.begin(case.pins))
        terminal[field] = dict(terminal[field], CI=42) if field == "ci_and_readiness" else "f" * 40
        with pytest.raises(ValueError):
            session.receipt(current, terminal)


def test_newer_attempt_is_not_invalidated_by_old_terminal_rollback(case):
    with admission.locked(case.pull) as session:
        old_current, old_terminal = evidence(case.pins, session.begin(case.pins))
        fresh = evidence(case.pins, session.begin(case.pins))
    with admission.locked(case.pull) as reader:
        with pytest.raises(ValueError):
            reader.receipt(old_current, dict(old_terminal, phase="ROLLED_BACK"))
        assert reader.receipt(*fresh)["phase"] == admission.PHASE
        reader.invalidate()
        with pytest.raises(ValueError):
            reader.receipt(*fresh)


@pytest.mark.parametrize("interrupted", [False, True], ids=["complete", "interrupted"])
def test_durable_app_only_journal_to_exact_workflow_observer(case, interrupted):
    """Normalized synthetic evidence, not an installed operator or publisher."""
    from service.server.tests import test_deployment_observer as observer

    path = case.pull.ROOT / "synthetic-app-only-journal.json"

    def readback():
        return case.pull.strict_json(path.read_bytes())

    with admission.locked(case.pull) as writer:
        ticket = writer.begin(case.pins)
        current, terminal = evidence(case.pins, ticket)
        replacing = dict(phase="REPLACING", **{k: case.pins[k] for k in admission.SOURCE}, **ticket)
        case.pull.atomic_json(path, replacing)
        staged = readback()
        assert staged == replacing
        completed = dict(staged, phase="APP_COMPLETE_BACKUP_PAUSED", completed_at=NOW)
        assert completed == terminal
        if not interrupted:
            case.pull.atomic_json(path, completed)

    # Open a fresh session. Even a healthy current snapshot cannot complete
    # an interrupted journal. A late write after invalidation cannot revive it.
    with admission.locked(case.pull) as reader:
        if interrupted:
            with pytest.raises(ValueError, match="inactive_app_only_attempt"):
                reader.receipt(current, readback())
            case.pull.atomic_json(path, completed)
        else:
            receipt = reader.receipt(current, readback())
            result = observer.observe(dict(status="ok", build_sha=SHA, deployed_sha=observer.OLD_SHA,
                                           app_only_release=receipt))
            assert result.failure == observer.PAUSED and result.printed == [observer.ERROR]
            assert not result.namespace["verified"] and len(result.calls) == 1
            assert result.clock.now == 0 and result.responses[0].closed
            # A later admission supersedes this per-version completion even
            # before it can replace the journal, on the very same SHA and run.
            reader.begin(case.pins)

    with admission.locked(case.pull) as reopened:
        assert readback() == terminal
        with pytest.raises(ValueError):
            reopened.receipt(current, readback())
    assert len(case.calls) == (1 if interrupted else 3)
