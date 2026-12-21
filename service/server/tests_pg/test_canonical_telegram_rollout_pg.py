"""Synthetic cutover with real cooperative locks and the unchanged PG claim path."""
import pytest

from news_events.telegram_rollout import RESERVED, UnsafeCutover, require_initial_cutover


def check(c, epoch=3):
    pins = {"candidate": {"build_sha": "a"*40, "config_digest": "sha256:" + "b"*64},
            "rollback": {"build_sha": "a"*40, "config_digest": "sha256:" + "c"*64}}
    probes = {slot: {role: {**pins[slot], "role": role, "protocol": protocol}
                     for role in ("scanner", "telegram")}
              for slot, protocol in [("candidate", "canonical_dispatch_v1"),
                                     ("rollback", "canonical_hold_v1")]}
    require_initial_cutover(c, epoch=epoch, pins=pins, probes=probes)


def seed(c, key, event_type, status):
    c.execute("""INSERT INTO scanner_telegram_outbox
        (dedupe_key,event_type,message,status,attempts,next_attempt_at,last_error,created_at)
        VALUES(?,?,'synthetic',?,0,'2000-01-01T00:00:00Z','keep','2000-01-01T00:00:00Z')""",
              (key, event_type, status))


def test_read_only_preflight_demands_both_role_locks_and_the_pinned_epoch(pg):
    from database import get_db_connection
    from cloud_runtime import ROLE_KEYS

    with get_db_connection() as c:
        c.execute("UPDATE ne_control SET mode='canonical',epoch=3,not_before='2026-12-01T00:00:00Z' WHERE id=1")
        seed(c, "entry:1", "entry", "pending")
    for role in ("scanner", "telegram"):
        with get_db_connection() as worker:
            worker.execute("SELECT pg_advisory_xact_lock(719322,?)", (ROLE_KEYS[role],))
            with pytest.raises(UnsafeCutover, match="stop_scanner"), get_db_connection() as c:
                check(c)
    with get_db_connection() as c:
        with pytest.raises(UnsafeCutover, match="epoch_mismatch"):
            check(c, epoch=2)
        check(c)
        with get_db_connection() as other:
            for key in (11, 13):
                assert not other.execute("SELECT pg_try_advisory_xact_lock(719322,?)", (key,)).fetchone()[0]
        assert c.execute("SELECT status FROM scanner_telegram_outbox").fetchone()[0] == "pending"
        assert c.execute("SELECT epoch FROM ne_control WHERE id=1").fetchone()[0] == 3
        c.execute("INSERT INTO scanner_settings VALUES('canonical_dispatch_v1:17','{}','synthetic')")
        with pytest.raises(UnsafeCutover, match="existing_protocol"):
            check(c)


def test_predecessor_sql_cannot_own_reserved_rows_or_safely_adopt_legacy_claims(pg):
    from database import get_db_connection
    from scanner_engine import _claim_telegram_outbox

    with get_db_connection() as c:
        c.execute("UPDATE ne_control SET mode='canonical',epoch=3,not_before='2026-12-01T00:00:00Z' WHERE id=1")
        for i, status in enumerate(("pending", "retry", "sending", "failed", *sorted(RESERVED))):
            c.execute("SAVEPOINT sample")
            seed(c, f"canonical:event{i}:v1:market_news", "market_news", status)
            with pytest.raises(UnsafeCutover, match="unresolved_outbox"):
                check(c)
            c.execute("ROLLBACK TO SAVEPOINT sample")
            c.execute("RELEASE SAVEPOINT sample")
        for i, status in enumerate(sorted(RESERVED)):
            seed(c, f"canonical:event{i}:v1:market_news", "market_news", status)
        seed(c, "entry:1", "entry", "pending")
        seed(c, "stock-news:2:v1:ABC", "stock_news", "retry")
    assert {r["dedupe_key"] for r in _claim_telegram_outbox()} == {"entry:1", "stock-news:2:v1:ABC"}
    assert not _claim_telegram_outbox()
    with get_db_connection() as c:
        rows = c.execute("""SELECT status,last_error FROM scanner_telegram_outbox
            WHERE dedupe_key LIKE 'canonical:%' ORDER BY id""").fetchall()
        assert [(r["status"], r["last_error"]) for r in rows] == [(s, "keep") for s in sorted(RESERVED)]
