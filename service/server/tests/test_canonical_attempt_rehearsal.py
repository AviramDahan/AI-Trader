"""Paired journal and synthetic outbox transitions, without a live sender."""
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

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
    fixture, rig = rehearsal
    original = rig.snapshot()
    with pytest.raises(fixture.Interrupted):
        rig.attempt(interrupt="between_arm_writes")
    assert not rig.calls and rig.snapshot() == original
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
    (None, None), (503, {"ok": False, "error_code": 503}),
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
