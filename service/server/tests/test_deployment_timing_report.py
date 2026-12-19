"""Exercise the offline CLI only. No Docker, application imports or network."""
import json
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[3] / "scripts/deployment_timing_report.py"
SHA, ATTEMPT, IMAGE = "a" * 40, "b" * 32, "sha256:" + "c" * 64


def at(clock):
    return "2026-11-08T" + clock + "Z"


def sample():
    checks = [dict(name=name, head_sha=SHA, event="push", head_branch="main",
                   head_repository={"full_name": "AviramDahan/AI-Trader"},
                   conclusion="success", created_at=at("13:00:00"), updated_at=at(finish))
              for name, finish in (("CI", "13:02:00"),
                                   ("Cloud readiness (no deployment)", "13:03:00"))]
    return dict(
        checks=checks,
        observer=dict(target_sha=SHA, conclusion="success",
                      created_at=at("13:03:02"), updated_at=at("13:19:12")),
        journal=dict(sha=SHA, attempt_id=ATTEMPT, new_image=IMAGE, phase="COMPLETE",
                     started_at=at("13:04:00"), updated_at=at("13:19:00")),
        request=dict(spec=dict(request_id=ATTEMPT, build_sha=SHA, image_id=IMAGE),
                     state="VERIFIED_COMPLETE", requested_at=at("13:05:00"),
                     observed_at=at("13:16:35"),
                     proof=dict(success_at=at("13:05:20"),
                                managed_request=dict(request_id=ATTEMPT, build_sha=SHA, predeploy=True,
                                                     started_at="2026-11-08T13:05:15.000000+00:00",
                                                     finished_at=at("13:16:33")))),
        candidate_startup=dict(sha=SHA, attempt_id=ATTEMPT, image_id=IMAGE, at=at("13:18:00"),
                               backup="resumed_verified_predeploy", new_snapshot_created=False),
    )


def run(data, valid=True):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    proc = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT)], input=raw,
                          capture_output=True, timeout=10)
    if not valid:
        assert proc.returncode == 2 and not proc.stdout
        assert proc.stderr == b"Invalid or inconsistent timing evidence.\n"
        return
    assert proc.returncode == 0 and not proc.stderr
    return json.loads(proc.stdout)


def test_success_keeps_intervals_distinct_and_reports_verified_startup_event():
    data = run(sample())
    assert data["sha"] == SHA and data["attempt_id"] == ATTEMPT
    assert data["candidate_checkpoint"] == "resumed_verified_predeploy"
    assert data["seconds"] == dict(
        paired_gates=180, observer_workflow=970, checks_start_to_observer_success=1152,
        gates_to_observer_success=972, gates_to_attempt=60, attempt_to_terminal=900, attempt_to_request=60,
        request_to_observation=695, request_to_managed_start=15, managed_backup=678,
        managed_finish_to_observation=2, backup_observed_to_complete=145,
        checks_start_to_journal_complete=1140,
    )
    assert "checkpoint_savings" in data["not_measured"]


def test_github_only_and_failed_poll_are_never_host_timings():
    data = sample()
    inputs = {k: data[k] for k in ("checks", "observer")}
    assert run(inputs)["seconds"]["attempt_to_terminal"] is None
    inputs["observer"].update(conclusion="failure", updated_at=at("14:55:02"))
    out = run(inputs)
    assert out["observer"] == "failure" and out["journal_phase"] is None
    assert out["seconds"]["observer_workflow"] == 6720
    assert out["seconds"]["checks_start_to_observer_success"] is None
    # A failed observer still cannot override an independent COMPLETE record.
    assert run(data)["seconds"]["checks_start_to_journal_complete"] == 1140


def test_explicit_checkpoint_exception_is_not_proof_of_another_export():
    data = sample()
    event = data["candidate_startup"]
    event.pop("new_snapshot_created")
    event["backup"] = "startup_checkpoint_unavailable"
    assert run(data)["candidate_checkpoint"] == event["backup"]
    del data["candidate_startup"]
    assert run(data)["candidate_checkpoint"] is None


def test_failed_backup_is_not_a_completed_export():
    data = sample()
    del data["candidate_startup"], data["request"]["proof"]
    data["observer"]["conclusion"] = "failure"
    data["journal"]["phase"] = data["request"]["state"] = "FAILED"
    out = run(data)
    assert out["backup_state"] == "FAILED"
    assert out["seconds"]["request_to_observation"] == 695
    assert out["seconds"]["managed_backup"] is None
    assert out["seconds"]["checks_start_to_journal_complete"] is None


@pytest.mark.parametrize("phase", ["ROLLED_BACK", "ROLLBACK_DEFERRED", "COMMITTING"])
def test_other_phases_never_count_as_deployments(phase):
    data = sample()
    data["journal"]["phase"] = phase
    data["observer"]["conclusion"] = "failure"
    out = run(data)
    assert out["journal_phase"] == phase
    assert out["seconds"]["attempt_to_terminal"] == (900 if phase == "ROLLED_BACK" else None)
    assert out["seconds"]["checks_start_to_journal_complete"] is None
    assert out["seconds"]["backup_observed_to_complete"] is None


@pytest.mark.parametrize(("path", "value"), [
    (("checks", 0, "event"), "pull_request"),
    (("checks", 0, "head_repository", "full_name"), "different/repo"),
    (("checks", 0, "head_branch"), "release"),
    (("checks", 0, "head_sha"), "d" * 40),
    (("checks", 1, "conclusion"), "failure"),
    (("observer", "target_sha"), "d" * 40),
    (("journal", "started_at"), "2026-11-08T13:04:00"),
    (("journal", "started_at"), at("13:01:00")),
    (("request", "spec", "request_id"), "d" * 32),
    (("request", "proof", "managed_request", "predeploy"), 1),
    (("request", "proof", "managed_request", "finished_at"), at("13:17:00")),
    (("request", "proof", "managed_request", "build_sha"), "d" * 40),
    (("candidate_startup", "image_id"), "sha256:" + "d" * 64),
    (("candidate_startup", "new_snapshot_created"), True),
    (("candidate_startup", "raw_output"), "sensitive-value-not-for-output"),
])
def test_malformed_mixed_or_unprojected_evidence_is_rejected_without_echo(path, value):
    data = sample()
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    run(data, valid=False)


def test_checkpoint_must_be_fresh_and_mapped_to_verified_job():
    data = sample()
    data["journal"]["updated_at"] = at("13:50:00")
    data["candidate_startup"]["at"] = at("13:35:21")
    run(data, valid=False)
    del data["request"]
    run(data, valid=False)


def test_bounded_and_ambiguous_input():
    raw = json.dumps(sample()).encode()
    run(b'{"checks":[],' + raw[1:], valid=False)
    run(b" " * 32768 + raw, valid=False)
    run(b"\xff", valid=False)


def test_published_observer_example_has_no_host_claim():
    docs = SCRIPT.parents[1] / "docs/deployment-timing-report.rst"
    raw = docs.read_text(encoding="utf-8").split(".. code-block:: json\n\n", 1)[1].split("\n\n", 1)[0]
    out = run(raw.encode())
    assert out["seconds"]["paired_gates"] == 494
    assert out["seconds"]["observer_workflow"] == 869
    assert out["seconds"]["checks_start_to_observer_success"] == 1365
    assert out["seconds"]["gates_to_observer_success"] == 871
    assert out["seconds"]["attempt_to_terminal"] is None
    assert out["candidate_checkpoint"] is None
