"""Offline deployment timings from *projected* records. No release decisions.

See docs/deployment-timing-report.rst. Never feed this tool raw command output.
"""
from datetime import datetime
import json
import re
import sys


LIMIT = 32768
CHECKS = {"CI", "Cloud readiness (no deployment)"}
TERMINAL = {"COMPLETE", "FAILED", "ROLLED_BACK", "INTERRUPTED"}
PHASES = TERMINAL | {"STARTED", "BUILDING", "PREDEPLOY_PENDING", "PREDEPLOY_VERIFIED",
                     "DRAIN_PENDING", "REPLACING", "COMMITTING", "ROLLING_BACK",
                     "ROLLBACK_DEFERRED", "DEFERRED_PREDEPLOY", "DEFERRED_DRAIN"}


def require(condition):
    if not condition:
        raise ValueError("inconsistent timing evidence")


def record(row, keys):
    require(type(row) is dict and set(row) == set(keys.split()))


def utc(value):
    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                         r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value))
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def elapsed(start, end):
    require(start <= end)
    return (end - start).total_seconds()


def backup_window(request, host, start, update, seconds):
    require(host["phase"] not in {"STARTED", "BUILDING"})
    verified = request["state"] == "VERIFIED_COMPLETE"
    require(verified or request["state"] == "FAILED")
    record(request, "spec state requested_at observed_at" + (" proof" if verified else ""))
    spec = request["spec"]
    record(spec, "request_id build_sha image_id")
    require(spec["request_id"] == host["attempt_id"] and spec["build_sha"] == host["sha"]
            and spec["image_id"] == host["new_image"] and spec["image_id"])
    requested, observed = utc(request["requested_at"]), utc(request["observed_at"])
    require(start <= requested <= observed <= update)
    # Includes launch, lock contention, observation and any rejoin delays.
    seconds["attempt_to_request"] = elapsed(start, requested)
    seconds["request_to_observation"] = elapsed(requested, observed)
    if not verified:
        require(host["phase"] in {"FAILED", "INTERRUPTED"})
        return

    proof = request["proof"]
    record(proof, "managed_request success_at")
    job = proof["managed_request"]
    record(job, "request_id build_sha predeploy started_at finished_at")
    require(job["predeploy"] is True and job["request_id"] == spec["request_id"]
            and job["build_sha"] == spec["build_sha"])
    began, finished = utc(job["started_at"]), utc(job["finished_at"])
    require(requested <= began <= utc(proof["success_at"]) <= finished <= observed)
    seconds["request_to_managed_start"] = elapsed(requested, began)
    seconds["managed_backup"] = elapsed(began, finished)
    seconds["managed_finish_to_observation"] = elapsed(finished, observed)
    if host["phase"] == "COMPLETE":
        seconds["backup_observed_to_complete"] = elapsed(observed, update)
    return observed, utc(proof["success_at"])


def checkpoint(event, host, window, update):
    # The daemon's bare log line has no identity. The envelope is mandatory.
    require(host["phase"] in TERMINAL | {"COMMITTING", "REPLACING", "ROLLING_BACK", "ROLLBACK_DEFERRED"})
    hit = event["backup"] == "resumed_verified_predeploy"
    require(hit or event["backup"] == "startup_checkpoint_unavailable")
    record(event, "sha attempt_id image_id at backup" + (" new_snapshot_created" if hit else ""))
    require(window is not None)
    observed, captured = window
    at = utc(event["at"])
    require(observed <= at <= update)
    require(event["sha"] == host["sha"] and event["attempt_id"] == host["attempt_id"]
            and event["image_id"] == host["new_image"])
    if hit:
        require(event["new_snapshot_created"] is False and elapsed(captured, at) <= 1800)
    return event["backup"]


def report(data):
    require(type(data) is dict and set(data) <= {
        "checks", "observer", "journal", "request", "candidate_startup"})
    checks = data["checks"]
    require(type(checks) is list and len(checks) == 2 and {c["name"] for c in checks} == CHECKS)
    sha = checks[0]["head_sha"]
    require(re.fullmatch("[0-9a-f]{40}", sha))
    starts, ends = [], {}
    for check in checks:
        record(check, "name head_sha head_repository event head_branch conclusion created_at updated_at")
        record(check["head_repository"], "full_name")
        require(check["head_repository"]["full_name"] == "AviramDahan/AI-Trader")
        require(check["head_sha"] == sha and check["event"] == "push"
                and check["head_branch"] == "main" and check["conclusion"] == "success")
        starts.append(utc(check["created_at"]))
        ends[check["name"]] = utc(check["updated_at"])
        require(starts[-1] <= ends[check["name"]])
    first, ready = min(starts), max(ends.values())
    seconds = dict.fromkeys((
        "observer_workflow", "checks_start_to_observer_success", "gates_to_observer_success",
        "gates_to_attempt",
        "attempt_to_terminal", "attempt_to_request", "request_to_observation",
        "request_to_managed_start", "managed_backup", "managed_finish_to_observation",
        "backup_observed_to_complete", "checks_start_to_journal_complete",
    ))
    seconds["paired_gates"] = elapsed(first, ready)
    out = dict(sha=sha, gates_ready_utc=ready.isoformat(), observer=None, journal_phase=None,
               backup_state=None, candidate_checkpoint=None, seconds=seconds,
               not_measured=["timer_only", "build_only", "backup_lock_only", "individual_role_health",
                             "rollback_only", "checkpoint_savings"])
    if "observer" in data:
        observer = data["observer"]
        record(observer, "target_sha conclusion created_at updated_at")
        result = observer["conclusion"]
        require(observer["target_sha"] == sha and result in {"success", "failure", "cancelled"})
        began, ended = utc(observer["created_at"]), utc(observer["updated_at"])
        require(began >= ends["Cloud readiness (no deployment)"])
        out["observer"] = result
        seconds["observer_workflow"] = elapsed(began, ended)
        if result == "success":
            seconds["checks_start_to_observer_success"] = elapsed(first, ended)
            seconds["gates_to_observer_success"] = elapsed(ready, ended)
    if "journal" not in data:
        require("request" not in data and "candidate_startup" not in data)
        return out

    host = data["journal"]
    record(host, "sha attempt_id new_image phase started_at updated_at")
    require(host["sha"] == sha and re.fullmatch("[0-9a-f]{32}", host["attempt_id"]))
    phase = host["phase"]
    require(phase in PHASES and (re.fullmatch("sha256:[0-9a-f]{64}", host["new_image"])
            or (host["new_image"] == "" and phase in {"STARTED", "BUILDING", "FAILED", "INTERRUPTED"})))
    start, update = utc(host["started_at"]), utc(host["updated_at"])
    require(ready <= start <= update)
    out.update(journal_phase=phase, attempt_id=host["attempt_id"])
    seconds["gates_to_attempt"] = elapsed(ready, start)
    if phase in TERMINAL:
        seconds["attempt_to_terminal"] = elapsed(start, update)
    if phase == "COMPLETE":
        seconds["checks_start_to_journal_complete"] = elapsed(first, update)
    window = None
    if "request" in data:
        window = backup_window(data["request"], host, start, update, seconds)
        out["backup_state"] = data["request"]["state"]
    if "candidate_startup" in data:
        out["candidate_checkpoint"] = checkpoint(data["candidate_startup"], host, window, update)
    return out


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def main():
    try:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        require(len(raw) <= LIMIT)
        result = report(json.loads(raw.decode("utf-8"), object_pairs_hook=unique))
    except (KeyError, OSError, ValueError, TypeError, RecursionError, OverflowError):
        print("Invalid or inconsistent timing evidence.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
