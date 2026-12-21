"""Two real connections in the disposable schema-7 PostgreSQL fixture only."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest

from news_events.telegram_journal import Claim, FenceLost, arm, expire_armed, record_response


def test_exactly_one_claimant_and_no_replay_after_receipt_rollback(pg):
    from database import get_db_connection

    at = datetime(2026, 12, 13, 8, tzinfo=timezone.utc)
    claim = Claim(17, 3, 1, "a" * 32, at + timedelta(seconds=30), "b" * 64, -100123, 52)
    with get_db_connection() as c:
        c.execute("INSERT INTO scanner_settings(key,value_json,updated_at) VALUES(?,?,?)",
                  (claim.key, claim.claimed_value(), at.isoformat()))

    barrier = Barrier(2)

    def contend():
        try:
            with get_db_connection() as c:
                barrier.wait(timeout=10)
                arm(c, claim, clock=lambda: at)
            return "committed"
        except FenceLost:
            return "fenced"

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(contend) for _ in range(2)]
        assert sorted(w.result(timeout=20) for w in workers) == ["committed", "fenced"]

    ack = {"ok": True, "result": {"message_id": 71, "chat": {"id": -100123}, "message_thread_id": 52}}
    with pytest.raises(FenceLost), get_db_connection() as c:
        record_response(c, replace(claim, owner="c" * 32), 200, ack, clock=lambda: at)
    with get_db_connection() as c:
        assert record_response(c, claim, 200, ack, clock=lambda: at).message_id == 71
        c.rollback()
    with pytest.raises(FenceLost), get_db_connection() as c:
        arm(c, claim, clock=lambda: at)
    with get_db_connection() as c:
        expire_armed(c, claim, clock=lambda: claim.deadline)
    with get_db_connection() as c:
        raw = c.execute("SELECT value_json FROM scanner_settings WHERE key=?", (claim.key,)).fetchone()[0]
        assert json.loads(raw)["state"] == "unknown"
        assert c.execute("SELECT count(*) FROM scanner_telegram_outbox").fetchone()[0] == 0
