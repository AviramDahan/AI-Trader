"""Offline A0 characterization of observed quotes and their provenance."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest


@pytest.fixture
def quotes(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("AI_TRADER_CLOUD", "true")  # Suppress deployment dotenv on import.
    for key in ("DATABASE_URL", "OPENROUTER_API_KEY", "TELEGRAM_BOT_TOKEN",
                "TELEGRAM_API_ID", "TELEGRAM_API_HASH", "STOCK_SCANNER_TOKEN"):
        monkeypatch.delenv(key + "_FILE", raising=False)
        monkeypatch.delenv(key, raising=False)
    import database
    import scanner_engine

    monkeypatch.setattr(database, "DATABASE_URL", "")
    monkeypatch.setenv("AI_TRADER_CLOUD", "false")
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE scanner_quotes (
            ticker TEXT PRIMARY KEY, price REAL NOT NULL,
            as_of TEXT NOT NULL, source TEXT NOT NULL)""")
        yield conn, scanner_engine.store_quote


def test_cross_source_observations_compare_instants_not_wall_time(quotes):
    conn, store = quotes
    cur = conn.cursor()
    store(cur, "TEST", 100.0, "2026-11-01T01:59:00-04:00", "minute")
    store(cur, "TEST", 101.0, "2026-11-01T01:00:00-05:00", "completed-bar")
    conn.commit()
    # Replayed equal instants and late arrivals must change neither price nor source.
    store(cur, "TEST", 999.0, "2026-11-01T06:00:00.000000Z", "replay")
    store(cur, "TEST", 998.0, "2026-11-01T07:59:59.999999+02:00", "late")
    rows = conn.execute("SELECT * FROM scanner_quotes").fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert (row["ticker"], row["price"], row["source"]) == ("TEST", 101.0, "completed-bar")
    assert datetime.fromisoformat(row["as_of"].replace("Z", "+00:00")) == datetime(
        2026, 11, 1, 6, tzinfo=timezone.utc
    )


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf"), -float("inf")])
def test_invalid_newer_quote_does_not_poison_the_watermark(quotes, bad):
    conn, store = quotes
    cur = conn.cursor()
    store(cur, "TEST", 100.0, "2026-01-02T15:00:00Z", "original")
    store(cur, "TEST", bad, "2026-01-02T15:02:00Z", "invalid")
    store(cur, "TEST", 101.0, "2026-01-02T15:01:00Z", "valid")
    row = conn.execute("SELECT * FROM scanner_quotes WHERE ticker=?", ("TEST",)).fetchone()
    assert (row["price"], row["source"]) == (101.0, "valid")
    assert datetime.fromisoformat(row["as_of"].replace("Z", "+00:00")) == datetime(
        2026, 1, 2, 15, 1, tzinfo=timezone.utc
    )
