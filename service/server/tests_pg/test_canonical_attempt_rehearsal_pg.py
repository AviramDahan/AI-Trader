"""Concurrent ownership and ACK rollback on two isolated PG connections."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from news_events.telegram_journal import FenceLost


def test_two_workers_one_synthetic_effect_then_receipt_rollback(pg, monkeypatch):
    from database import get_db_connection

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tests" / "fixtures"))
    from canonical_attempt_rehearsal import Interrupted, Rehearsal

    rig = Rehearsal(get_db_connection)
    barrier = Barrier(2)

    def contend():
        barrier.wait(timeout=10)
        try:
            rig.attempt(interrupt="receipt_rollback")
        except Interrupted:
            return "receipt_rolled_back"
        except FenceLost:
            return "fenced"
        pytest.fail("unexpected completion")

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(contend) for _ in range(2)]
        assert sorted(w.result(timeout=20) for w in workers) == ["fenced", "receipt_rolled_back"]
    row, receipt = rig.snapshot()
    assert (row["status"], row["attempts"], receipt["state"]) == ("cn1_armed", 1, "armed")
    assert row["sent_at"] is None and receipt["message_id"] is None
    rig.sweep()
    with pytest.raises(FenceLost):
        rig.attempt()
    row, receipt = rig.snapshot()
    assert (row["status"], receipt["state"]) == ("cn1_unknown", "unknown")
    assert len(rig.calls) == 1
