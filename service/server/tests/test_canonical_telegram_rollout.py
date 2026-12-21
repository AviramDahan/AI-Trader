"""No sender or external I/O. Exercise the actual predecessor SQLite claim query."""
import sqlite3

import pytest

from news_events.telegram_rollout import (
    RESERVED, UnsafeCutover, journal_lane, require_image_pairs, require_initial_cutover,
)


def evidence():
    pins = {"candidate": {"build_sha": "a"*40, "config_digest": "sha256:" + "b"*64},
            "rollback": {"build_sha": "a"*40, "config_digest": "sha256:" + "c"*64}}
    probes = {slot: {role: {**pins[slot], "role": role, "protocol": protocol}
                     for role in ("scanner", "telegram")}
              for slot, protocol in [("candidate", "canonical_dispatch_v1"),
                                     ("rollback", "canonical_hold_v1")]}
    return pins, probes


def test_evidence_requires_two_distinct_images_even_at_the_same_source_revision():
    pins, probes = evidence()
    require_image_pairs(pins, probes)
    pins["rollback"] = dict(pins["candidate"])
    for probe in probes["rollback"].values():
        probe.update(pins["candidate"])
    with pytest.raises(UnsafeCutover, match="distinct_hold_bridge"):
        require_image_pairs(pins, probes)


@pytest.mark.parametrize("slot", ["candidate", "rollback"])
@pytest.mark.parametrize("change", [
    {"protocol": "legacy"}, {"protocol": None}, {"role": "scanner"},
    {"build_sha": "f"*40}, {"config_digest": "sha256:" + "d"*64},
])
def test_mixed_worker_and_unsafe_rollback_evidence_are_rejected(slot, change):
    pins, probes = evidence()
    probes[slot]["telegram"].update(change)
    with pytest.raises(UnsafeCutover, match="incompatible_workers"):
        require_image_pairs(pins, probes)


def test_missing_worker_unpinned_image_and_local_connection_fail_closed():
    pins, probes = evidence()
    with pytest.raises(UnsafeCutover, match="postgres_transaction"):
        require_initial_cutover(None, epoch=3, pins=pins, probes=probes)
    del probes["candidate"]["scanner"]
    with pytest.raises(UnsafeCutover, match="role_evidence"):
        require_image_pairs(pins, probes)
    pins["candidate"]["config_digest"] = "latest"
    with pytest.raises(UnsafeCutover, match="immutable_image"):
        require_image_pairs(pins, probes)


def test_ownership_is_not_inferred_from_a_key_or_event_type_alone():
    row = dict(dedupe_key="canonical:event:v1:market_news", event_type="market_news", status="cn1_ready")
    link = dict(dedupe_key=row["dedupe_key"], event_id="event", epoch=3, version="v1", topic="market_news")
    assert journal_lane(row, link, epoch=3)
    for status in ("pending", "retry", "sending", "sent", "cn1_not_supported"):
        assert not journal_lane({**row, "status": status}, link, epoch=3)
    for kind in ("entry", "sec_intelligence", "community_discussion", "stock_news"):
        assert not journal_lane({**row, "event_type": kind}, link, epoch=3)
    for change in ({"version": "v2"}, {"epoch": 2}, {"event_id": "other"}, {"topic": "other"}):
        assert not journal_lane(row, {**link, **change}, epoch=3)
    assert not journal_lane(row, None, epoch=3)
    for key, expected in [("market-news:12:v1", False), ("canonical:general-v1:bad", False),
                          ("canonical:general-v1:" + "d"*64, True)]:
        assert journal_lane({**row, "dedupe_key": key}, {**link, "dedupe_key": key}, epoch=3) is expected


def test_real_legacy_sqlite_claim_ignores_every_reserved_state(monkeypatch):
    import database
    import scanner_engine

    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    try:
        c.execute("""CREATE TABLE scanner_telegram_outbox(
            id INTEGER PRIMARY KEY, dedupe_key TEXT UNIQUE, event_type TEXT, status TEXT,
            attempts INTEGER, next_attempt_at TEXT, last_error TEXT)""")
        due = "2000-01-01T00:00:00Z"
        rows = [(f"canonical:event{i}:v1:market_news", "market_news", status, 0, due, "keep")
                for i, status in enumerate(sorted(RESERVED))]
        rows += [("entry:1", "entry", "pending", 0, due, None),
                 ("stock-news:2:v1:ABC", "stock_news", "retry", 1, due, None)]
        c.executemany("INSERT INTO scanner_telegram_outbox VALUES(NULL,?,?,?,?,?,?)", rows)
        c.commit()
        monkeypatch.setattr(database, "DATABASE_URL", "")
        monkeypatch.setattr(scanner_engine, "get_db_connection", lambda: c)
        claimed = scanner_engine._claim_telegram_outbox()
        assert {r["dedupe_key"] for r in claimed} == {"entry:1", "stock-news:2:v1:ABC"}
        assert not scanner_engine._claim_telegram_outbox()
        retained = c.execute("""SELECT dedupe_key,event_type,status,attempts,next_attempt_at,last_error
            FROM scanner_telegram_outbox WHERE dedupe_key LIKE 'canonical:%' ORDER BY id""")
        assert list(map(tuple, retained)) == rows[:-2]
    finally:
        c.close()
