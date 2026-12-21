"""Paired journal and synthetic outbox transitions, without a live sender."""
import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from news_events.telegram_attempt import expire_attempt, run_attempt
from news_events.telegram_journal import FenceLost


@pytest.fixture
def rehearsal(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "fixtures"))
    import canonical_attempt_rehearsal as fixture

    def connect():
        c = sqlite3.connect(tmp_path / "synthetic.sqlite")
        c.row_factory = sqlite3.Row
        return c

    c = connect()
    try:
        c.executescript("""
            PRAGMA application_id=20261213;
            CREATE TABLE ne_control(id INTEGER PRIMARY KEY, mode TEXT, epoch INTEGER, not_before TEXT);
            INSERT INTO ne_control VALUES(1,'phase1',0,'');
            CREATE TABLE ne_events(event_id,body_json,evidence_version,status,reason,created_at,updated_at);
            CREATE TABLE ne_delivery(event_id,version,topic,tickers_json,status,created_at);
            CREATE TABLE ne_outbox(dedupe_key TEXT PRIMARY KEY,event_id,version,topic,epoch);
            CREATE TABLE scanner_telegram_outbox(
                id INTEGER PRIMARY KEY,dedupe_key TEXT UNIQUE,event_type,message,status,attempts,
                next_attempt_at,last_error,created_at,sent_at);
            CREATE TABLE scanner_settings(key TEXT PRIMARY KEY,value_json,updated_at);
        """)
    finally:
        c.close()
    return fixture, fixture.Rehearsal(connect)


def test_only_confirmed_commit_exposes_success(rehearsal):
    _, rig = rehearsal
    assert rig.attempt().kind == "ack"
    row, receipt = rig.snapshot()
    assert (row["status"], row["attempts"], receipt["message_id"]) == ("sent", 1, 71)
    assert row["sent_at"] and not row["last_error"]
    with pytest.raises(FenceLost):
        rig.attempt()
    assert len(rig.calls) == 1


def test_interrupted_arm_rolls_back_both_records_before_effect(rehearsal):
    _, rig = rehearsal
    original = rig.snapshot()
    with rig.store.transaction(True) as c:
        c.execute("""CREATE TRIGGER reject_arm BEFORE UPDATE OF status ON scanner_telegram_outbox
            WHEN NEW.status='cn1_armed' BEGIN SELECT RAISE(ABORT,'arm refused'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="arm refused"):
        rig.attempt()
    assert not rig.calls and rig.snapshot() == original
    with rig.store.transaction(True) as c:
        c.execute("DROP TRIGGER reject_arm")
    assert rig.attempt().kind == "ack"


@pytest.mark.parametrize("point,calls", [
    ("arm_commit_uncertain", 0), ("after_recorded_effect", 1), ("receipt_rollback", 1),
])
def test_possible_acceptance_is_not_reclaimable_even_after_expiry(rehearsal, point, calls):
    fixture, rig = rehearsal
    with pytest.raises(fixture.Interrupted):
        rig.attempt(interrupt=point)
    row, receipt = rig.snapshot()
    assert (row["status"], row["attempts"], receipt["state"]) == ("cn1_armed", 1, "armed")
    with pytest.raises(FenceLost):
        rig.attempt()
    rig.sweep()
    row, receipt = rig.snapshot()
    assert (row["status"], receipt["state"], receipt["message_id"]) == ("cn1_unknown", "unknown", None)
    assert row["last_error"] == fixture.HOLD and row["sent_at"] is None
    with pytest.raises(FenceLost):
        rig.attempt()
    assert len(rig.calls) == calls


def test_lost_completion_confirmation_is_reconciled_by_read_only_snapshot(rehearsal):
    fixture, rig = rehearsal
    with pytest.raises(fixture.Interrupted):
        rig.attempt(interrupt="receipt_commit_uncertain")
    row, receipt = rig.snapshot()
    assert (row["status"], receipt["state"], receipt["message_id"]) == ("sent", "ack", 71)
    with pytest.raises(FenceLost):
        rig.attempt()
    assert len(rig.calls) == 1


@pytest.mark.parametrize("response", [
    None, "sent", (200,), (None, None), (503, {"ok": False, "error_code": 503}),
    (200, {"ok": True, "result": {"chat": {"id": -100123}, "message_thread_id": 52}}),
])
def test_unknown_result_is_held_in_both_records(rehearsal, response):
    _, rig = rehearsal
    assert rig.attempt(response).kind == "unknown"
    row, receipt = rig.snapshot()
    assert (row["status"], receipt["state"]) == ("cn1_unknown", "unknown")
    with pytest.raises(FenceLost):
        rig.attempt()
    assert len(rig.calls) == 1


@pytest.mark.parametrize("sql", [
    "UPDATE ne_control SET epoch=4",
    "UPDATE ne_control SET mode='phase1'",
    "UPDATE ne_outbox SET version='v2'",
    "UPDATE ne_delivery SET status='cancelled'",
    "UPDATE scanner_telegram_outbox SET status='pending'",
    "UPDATE scanner_telegram_outbox SET event_type='entry'",
    "UPDATE scanner_telegram_outbox SET message='changed'",
    "UPDATE scanner_telegram_outbox SET attempts=1",
    "UPDATE scanner_telegram_outbox SET next_attempt_at='2026-12-14T00:00:00Z'",
])
def test_rebound_claim_cannot_reach_recording_boundary(rehearsal, sql):
    _, rig = rehearsal
    with rig.store.transaction(True) as c:
        c.execute(sql)
    before = rig.snapshot()
    with pytest.raises(FenceLost):
        rig.attempt()
    assert not rig.calls and rig.snapshot() == before


def test_wrong_owner_and_sql_failure_cannot_commit_half_a_receipt(rehearsal):
    _, rig = rehearsal
    with pytest.raises(FenceLost):
        rig.attempt(claim=replace(rig.claim, owner="f"*32))
    assert not rig.calls
    with rig.store.transaction(True) as c:
        c.execute("""CREATE TRIGGER reject_receipt BEFORE UPDATE OF status ON scanner_telegram_outbox
            WHEN NEW.status='sent' BEGIN SELECT RAISE(ABORT,'receipt refused'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="receipt refused"):
        rig.attempt()
    row, receipt = rig.snapshot()
    assert (row["status"], receipt["state"]) == ("cn1_armed", "armed")
    rig.sweep()
    with pytest.raises(FenceLost):
        rig.attempt()
    assert len(rig.calls) == 1


@pytest.mark.parametrize("code", [400, 401, 403, 404, 429])
def test_known_rejections_never_enter_generic_retry(rehearsal, code):
    _, rig = rehearsal
    body = {"ok": False, "error_code": code, "description": "raw provider error"}
    if code == 429:
        body["parameters"] = {"retry_after": 13}
    result = rig.attempt((code, body))
    row, receipt = rig.snapshot()
    kind = "rate_limited" if code == 429 else "rejected"
    assert (result.kind, receipt["state"], row["status"]) == (kind, kind, "failed")
    assert receipt["retry_after"] == (13 if code == 429 else None)
    assert row["sent_at"] is None and row["last_error"] == "canonical_" + kind
    assert "raw provider error" not in str(receipt)
    with pytest.raises(FenceLost):
        rig.attempt()
    assert len(rig.calls) == 1


@pytest.mark.parametrize("answers,status", [
    ([None], "cn1_claimed"), ([1], "cn1_claimed"), ([True, False], "cn1_armed"),
])
def test_policy_must_explicitly_admit_before_and_after_arm(rehearsal, answers, status):
    _, rig = rehearsal
    decisions = iter(answers)
    with pytest.raises(FenceLost, match="canonical_admission_denied"):
        rig.attempt(admit=lambda *args: next(decisions))
    assert not rig.calls and rig.snapshot()[0]["status"] == status


@pytest.mark.parametrize("sql", [
    "UPDATE ne_control SET epoch=4",
    "UPDATE ne_delivery SET status='cancelled'",
    "UPDATE scanner_telegram_outbox SET message='changed'",
    "UPDATE scanner_telegram_outbox SET last_error=NULL",
    "UPDATE scanner_settings SET value_json='{}'",
])
def test_recheck_durable_pair_on_fresh_connection_before_send(rehearsal, sql):
    fixture, rig = rehearsal

    @contextmanager
    def transaction(write):
        with rig.store.transaction(write) as c:
            yield c
        with rig.store.transaction(True) as c:
            c.execute(sql)

    with pytest.raises(FenceLost):
        run_attempt(rig.claim, transaction=transaction, clock=lambda: fixture.NOW,
                    admit=lambda *args: True, send=lambda **kw: pytest.fail("stale send"))


@pytest.mark.parametrize("elapsed,calls", [(0, 0), (1, 0), (2, 0), (3, 1)])
def test_exact_deadline_fences_arm_verification_handoff_and_receipt(rehearsal, elapsed, calls):
    fixture, rig = rehearsal
    times = iter([fixture.NOW] * elapsed + [fixture.DUE])
    with pytest.raises(FenceLost):
        rig.attempt(clock=lambda: next(times))
    row, receipt = rig.snapshot()
    assert len(rig.calls) == calls
    if elapsed == 0:
        assert (row["status"], receipt["state"]) == ("cn1_claimed", "claimed")
    else:
        assert (row["status"], receipt["state"]) == ("cn1_armed", "armed")
        with pytest.raises(FenceLost):
            expire_attempt(rig.claim, transaction=rig.store.transaction, clock=lambda: fixture.NOW)
        expire_attempt(rig.claim, transaction=rig.store.transaction, clock=lambda: fixture.DUE)
        assert rig.snapshot()[0]["status"] == "cn1_unknown"


@pytest.mark.parametrize("field,value", [("chat_id", -100124), ("thread_id", 51), ("thread_id", None)])
def test_changed_destination_cannot_inherit_claim(rehearsal, field, value):
    _, rig = rehearsal
    with pytest.raises(FenceLost, match="journal_missing_or_changed"):
        rig.attempt(claim=replace(rig.claim, **{field: value}))
    assert not rig.calls


@pytest.mark.parametrize("sql", [
    "UPDATE scanner_settings SET value_json='{}'",
    "UPDATE scanner_telegram_outbox SET attempts=2",
    "UPDATE ne_control SET mode='phase1'",
])
def test_late_ack_cannot_overwrite_replacement_state(rehearsal, sql):
    fixture, rig = rehearsal
    changed = []

    def late_response(**kwargs):
        with rig.store.transaction(True) as c:
            c.execute(sql)
        changed.append(rig.snapshot())
        return fixture.ACK

    with pytest.raises(FenceLost):
        run_attempt(rig.claim, transaction=rig.store.transaction, clock=lambda: fixture.NOW,
                    admit=lambda *args: True, send=late_response)
    assert changed == [rig.snapshot()]
    assert changed[0][0]["sent_at"] is None
