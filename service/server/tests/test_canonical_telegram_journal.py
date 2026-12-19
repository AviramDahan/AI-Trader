"""Journal transitions only, on a synthetic in-memory SQLite table."""
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from news_events.telegram_journal import Claim, FenceLost, arm, expire_armed, record_response
from news_events.telegram_receipt import Outcome, UNKNOWN


NOW = datetime(2026, 12, 13, 8, tzinfo=timezone.utc)
CLAIM = Claim(17, 3, 1, "a" * 32, NOW + timedelta(seconds=30), "b" * 64, -100123, 52)
ACK = {"ok": True, "result": {"chat": {"id": -100123}, "message_thread_id": 52,
                              "message_id": 71, "text": "not retained"}}


def now():
    return NOW


@pytest.fixture
def db():
    c = sqlite3.connect(":memory:")
    try:
        c.execute("CREATE TABLE scanner_settings(key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT)")
        c.execute("INSERT INTO scanner_settings VALUES(?,?,?)",
                  (CLAIM.key, CLAIM.claimed_value(), NOW.isoformat()))
        c.commit()
        c.execute("BEGIN IMMEDIATE")
        yield c
    finally:
        c.close()


def read(c):
    raw = c.execute("SELECT value_json FROM scanner_settings WHERE key=?", (CLAIM.key,)).fetchone()[0]
    assert "-100123" not in raw and "not retained" not in raw
    return json.loads(raw)


@pytest.mark.parametrize("change", [
    {"owner": "c" * 32}, {"attempt": 2}, {"binding": "c" * 64}, {"epoch": 4},
    {"row_id": 18}, {"chat_id": -100124}, {"thread_id": None},
    {"deadline": CLAIM.deadline + timedelta(microseconds=1)},
])
def test_same_deadline_is_not_lease_identity(db, change):
    stale = replace(CLAIM, **change)
    with pytest.raises(FenceLost):
        arm(db, stale, clock=now)
    arm(db, CLAIM, clock=now)
    with pytest.raises(FenceLost):
        record_response(db, stale, 200, ACK, clock=now)
    with pytest.raises(FenceLost):
        expire_armed(db, stale, clock=lambda: NOW + timedelta(days=1))
    assert read(db)["state"] == "armed"


def test_transaction_and_exclusive_deadline_required(db):
    db.commit()
    with pytest.raises(RuntimeError, match="caller_write_transaction_required"):
        arm(db, CLAIM, clock=now)
    db.execute("BEGIN")
    with pytest.raises(FenceLost):
        arm(db, CLAIM, clock=lambda: CLAIM.deadline)
    with pytest.raises(ValueError, match="aware_datetime_required"):
        arm(db, CLAIM, clock=lambda: NOW.replace(tzinfo=None))
    assert read(db)["state"] == "claimed"


def test_only_expiry_sweep_may_finalize_at_the_deadline(db):
    arm(db, CLAIM, clock=now)
    with pytest.raises(FenceLost):
        expire_armed(db, CLAIM, clock=now)
    with pytest.raises(FenceLost):
        record_response(db, CLAIM, 200, ACK, clock=lambda: CLAIM.deadline)
    expire_armed(db, CLAIM, clock=lambda: CLAIM.deadline)
    assert read(db)["state"] == "unknown"
    with pytest.raises(FenceLost):
        arm(db, CLAIM, clock=now)


def test_receipt_rollback_never_recreates_claim(db):
    arm(db, CLAIM, clock=now)
    db.commit()
    db.execute("BEGIN")
    assert record_response(db, CLAIM, 200, ACK, clock=now) == Outcome("ack", message_id=71)
    db.rollback()
    db.execute("BEGIN")
    assert read(db)["state"] == "armed"
    with pytest.raises(FenceLost):
        arm(db, CLAIM, clock=now)
    expire_armed(db, CLAIM, clock=lambda: NOW + timedelta(seconds=301))
    assert read(db)["state"] == "unknown"


@pytest.mark.parametrize("status,body,expected", [
    (200, ACK, Outcome("ack", message_id=71)),
    (200, {"ok": True, "result": {}}, UNKNOWN),
    (200, {"ok": True, "result": {**ACK["result"], "message_thread_id": 53}}, UNKNOWN),
    (None, None, UNKNOWN),
    (503, {"ok": False, "error_code": 503}, UNKNOWN),
    (403, {"ok": False, "error_code": 403}, Outcome("rejected")),
    (429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 15}},
     Outcome("rate_limited", retry_after=15)),
])
def test_final_transition_is_single_use(db, status, body, expected):
    arm(db, CLAIM, clock=now)
    with pytest.raises(FenceLost):
        arm(db, CLAIM, clock=now)
    assert record_response(db, CLAIM, status, body, clock=now) == expected
    saved = read(db)
    assert saved["state"] == expected.kind
    assert saved["message_id"] == expected.message_id
    assert saved["retry_after"] == expected.retry_after
    with pytest.raises(FenceLost):
        record_response(db, CLAIM, 200, ACK, clock=now)
    assert read(db) == saved


def test_missing_or_corrupted_journal_is_never_initialized(db):
    db.execute("UPDATE scanner_settings SET value_json='{}'")
    with pytest.raises(FenceLost):
        arm(db, CLAIM, clock=now)
    assert read(db) == {}
    db.execute("DELETE FROM scanner_settings")
    with pytest.raises(FenceLost):
        arm(db, CLAIM, clock=now)
    assert db.execute("SELECT count(*) FROM scanner_settings").fetchone()[0] == 0
