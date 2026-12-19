"""Inactive app-only admission fence. For a trusted controller, never an HTTP client.

No entry point, journal upgrade, release action or publication. See
docs/app-only-observer.rst for the required lock and producer contract.
"""
from contextlib import contextmanager
from http.client import HTTPSConnection
import secrets
import ssl
import time

from .app_only_receipt import PHASE, project


REPO = "AviramDahan/AI-Trader"
WORKFLOW = 367604446
READINESS_NAME = "Cloud readiness (no deployment)"
MAX_BYTES = 128 * 1024
SOURCE = ("build_sha", "tree", "candidate_image", "previous_image", "ci_and_readiness")


def require(condition):
    if not condition:
        raise ValueError("unverified_app_only_admission")


def positive(value):
    return type(value) is int and value > 0


def _verify_run(controller, binding):
    """Re-read the current run, NOT a historical attempts/N response."""
    run_id, attempt = binding["readiness_run_id"], binding["readiness_run_attempt"]
    require(positive(run_id) and positive(attempt))
    connection = HTTPSConnection("api.github.com", timeout=10, context=ssl.create_default_context())
    try:
        connection.request("GET", f"/repos/{REPO}/actions/runs/{run_id}", headers={
            "User-Agent": "AI-Trader-app-only-observation", "Cache-Control": "no-cache"})
        response = connection.getresponse()
        require(response.status == 200)  # No redirect, token or alternate origin.
        raw = response.read(MAX_BYTES + 1)
        require(0 < len(raw) <= MAX_BYTES)
    finally:
        connection.close()
    row = controller.strict_json(raw)
    expected = dict(id=run_id, run_attempt=attempt, workflow_id=WORKFLOW,
                    name=READINESS_NAME, path=".github/workflows/cloud-readiness.yml",
                    head_sha=binding["build_sha"], head_branch="main", event="push",
                    status="completed", conclusion="success")
    require(type(row) is dict and all(type(row.get(k)) is type(v) and row[k] == v
                                      for k, v in expected.items()))
    for field in ("repository", "head_repository"):
        require(type(row.get(field)) is dict and row[field].get("full_name") == REPO)


def _validate(controller, binding):
    controller.exact_sha(binding["build_sha"])
    controller.exact_sha(binding["tree"])
    for key in ("candidate_image", "previous_image"):
        controller.exact_image(binding[key])
    require(binding["candidate_image"] != binding["previous_image"])
    runs = binding["ci_and_readiness"]
    require(type(runs) is dict and len(runs) >= 2
            and all(type(k) is str and k and positive(v) for k, v in runs.items())
            and runs.get(READINESS_NAME) == binding["readiness_run_id"]
            and list(runs.values()).count(binding["readiness_run_id"]) == 1)
    require(positive(binding["readiness_run_id"]) and positive(binding["readiness_run_attempt"]))


@contextmanager
def locked(controller):
    """Use IN PLACE OF the outer deployment_lock, never as a parallel lock."""
    with controller.deployment_lock():
        admission = _Admission(controller)
        try:
            yield admission
        except BaseException:
            if admission.began:
                admission.invalidate()
            raise
        finally:
            admission.controller = None


class _Admission:
    def __init__(self, controller):
        self.controller = controller
        self.began = False
        self.path = controller.ROOT / "app-only-admission-v1.json"

    def _read(self):
        require(self.controller is not None)
        return self.controller.strict_json(self.controller.protected_bytes(self.path, 16384))

    def _store(self, record):
        require(self.controller is not None)
        self.controller.atomic_json(self.path, record)
        require(self._read() == record)

    def invalidate(self):
        """Before any replacement, failure, rollback, unpause or full takeover."""
        self._store({"version": 1, "state": "INVALID"})

    def begin(self, pins):
        """New attempt only. Input is a projection of protected, verified pins."""
        self.invalidate()
        binding = {k: pins[k] for k in (*SOURCE, "readiness_run_id", "readiness_run_attempt")}
        _validate(self.controller, binding)
        _verify_run(self.controller, binding)
        binding.update(version=1, state="BOUND", attempt_id=secrets.token_hex(16),
                       started_at=int(time.time()))
        self._store(binding)
        self.began = True
        # Include these values in the NEW durable journal before REPLACING.
        return {k: binding[k] for k in ("attempt_id", "started_at", "readiness_run_attempt")}

    def receipt(self, current, terminal):
        """Revalidate under lock. Any error means withhold, never reuse a cached receipt."""
        binding = self._read()
        require(type(binding.get("version")) is int and binding["version"] == 1
                and binding["state"] == "BOUND")
        _validate(self.controller, binding)
        require(current["attempt_id"] == terminal["attempt_id"] == binding["attempt_id"])
        if (current["phase"] != PHASE or terminal["phase"] != PHASE
                or current["backups_paused"] is not True or current["failed_or_superseded"] is not False):
            self.invalidate()
            raise ValueError("inactive_app_only_attempt")
        require(current["operator_checks_verified"] is True)
        for key in (*SOURCE, "attempt_id", "readiness_run_attempt", "started_at"):
            require(type(terminal.get(key)) is type(binding[key]) and terminal[key] == binding[key])
        require(all(positive(v) for v in terminal["ci_and_readiness"].values()))
        require(type(current["started_at"]) is int and current["started_at"] == binding["started_at"])
        _verify_run(self.controller, binding)
        completed = dict(phase=PHASE, sha=binding["build_sha"], image_id=binding["candidate_image"],
                         attempt_id=binding["attempt_id"], readiness_run_id=binding["readiness_run_id"],
                         readiness_run_attempt=binding["readiness_run_attempt"],
                         completed_at=terminal["completed_at"])
        result = project(current, completed, now=int(time.time()))
        require(result is not None)
        return result
