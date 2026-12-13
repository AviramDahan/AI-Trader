"""Synthetic Yahoo 5m observations through the scheduled paper monitor."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd
import pytest


OBSERVED = datetime(2026, 9, 28, 14, 36, tzinfo=timezone.utc)
START = pd.Timestamp("2026-09-28T13:30:00Z")


@pytest.fixture
def provider(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("AI_TRADER_CLOUD", "true")  # Suppress local dotenv on import.
    for key in ("DATABASE_URL", "OPENROUTER_API_KEY", "TELEGRAM_BOT_TOKEN",
                "TELEGRAM_API_ID", "TELEGRAM_API_HASH", "STOCK_SCANNER_TOKEN"):
        monkeypatch.delenv(key + "_FILE", raising=False)
        monkeypatch.delenv(key, raising=False)
    import database
    import scanner_engine as engine

    monkeypatch.setenv("AI_TRADER_CLOUD", "false")
    monkeypatch.setenv("STOCK_SCANNER_EXTENDED_EXITS_FROM", "")
    monkeypatch.setattr(database, "DATABASE_URL", "")
    monkeypatch.setattr(database, "_SQLITE_DB_PATH", str(tmp_path / "bars.db"))
    ticker = Mock()
    monkeypatch.setattr(engine.yf, "Ticker", ticker)
    with patch.object(engine, "datetime", wraps=datetime) as clock:
        clock.now.side_effect = lambda tz=None: OBSERVED.astimezone(tz)
        yield engine, ticker.return_value.history


def candles(index):
    return pd.DataFrame(dict(Open=101., High=102., Low=101., Close=101.),
                        index=pd.DatetimeIndex(index))


@pytest.mark.parametrize("offset", ["1min", "1s", "1us", "1ns"])
def test_completed_start_must_be_exactly_on_grid(provider, offset):
    engine, history = provider
    history.return_value = candles([START + pd.Timedelta(offset)])
    with pytest.raises(ValueError):
        engine._bar_dicts("TEST", START.to_pydatetime())


def test_missing_timestamp_cannot_be_classified_as_complete(provider):
    engine, history = provider
    history.return_value = candles([pd.NaT])
    with pytest.raises(ValueError):
        engine._bar_dicts("TEST", START.to_pydatetime())


def test_timestamped_rows_without_prices_are_not_an_empty_response(provider):
    engine, history = provider
    history.return_value = pd.DataFrame(index=[START])
    with pytest.raises(ValueError):
        engine._bar_dicts("TEST", START - timedelta(minutes=5))


@pytest.mark.parametrize("field,value", [
    ("Open", 0), ("Low", -1), ("High", float("inf")), ("Close", float("nan")),
    ("Open", 103), ("Close", 100), ("Low", 103), ("Open", pd.NA),
])
def test_invalid_completed_prices_are_not_a_missing_bar(provider, field, value):
    engine, history = provider
    history.return_value = candles([START])
    history.return_value[field] = value
    with pytest.raises(ValueError):
        engine._bar_dicts("TEST", START - timedelta(minutes=5))


def test_only_eligible_rows_are_validated_and_times_stay_in_utc(provider, monkeypatch):
    engine, history = provider
    monkeypatch.setenv("STOCK_SCANNER_EXTENDED_EXITS_FROM", "2026-09-28T13:00:00Z")
    # Naive provider labels are New York time. Ignore the old, pre-activation
    # and still forming rows, even though they are off grid and malformed.
    history.return_value = candles(["2026-09-28 09:30", "2026-09-28 07:01",
                                    "2026-09-28 08:01", "2026-09-28 10:31:00.000000001",
                                    "2026-09-28 09:05"])
    history.return_value.iloc[1:4, 2] = -1
    bars = engine._bar_dicts("TEST", datetime(2026, 9, 28, 12, tzinfo=timezone.utc))
    assert [(b["at"], b["execution_session"]) for b in bars] == [
        ("2026-09-28T13:05:00Z", "extended"), ("2026-09-28T13:30:00Z", "regular")
    ]


@pytest.mark.parametrize("field,value", [
    ("Open", 101.5), ("High", 103.), ("Low", 100.), ("Close", 101.0000000001),
])
def test_conflicting_completed_prices_are_not_interchangeable(provider, field, value):
    engine, history = provider
    frame = candles([START, START])
    frame.iloc[1, frame.columns.get_loc(field)] = value
    history.return_value = frame
    with pytest.raises(ValueError, match="Conflicting OHLC"):
        engine._bar_dicts("TEST", START - timedelta(minutes=5))


def test_repeated_observations_match_clean_history_after_eligibility_filters(provider, monkeypatch):
    engine, history = provider
    monkeypatch.setenv("STOCK_SCANNER_EXTENDED_EXITS_FROM", "2026-09-28T13:00:00Z")
    since = START - timedelta(hours=1)
    clean = candles([START - timedelta(minutes=25), START])
    history.return_value = clean
    expected = engine._bar_dicts("TEST", since)
    assert [bar["execution_session"] for bar in expected] == ["extended", "regular"]

    # Contradictions at the lower bound, before activation and in an incomplete
    # candle are not part of this batch. Volume is not execution evidence.
    ignored = candles([since, START - timedelta(minutes=35), START + timedelta(minutes=65)])
    frame = pd.concat([clean, ignored, clean, ignored.assign(Low=99.)]).iloc[::-1].copy()
    frame["Volume"] = range(len(frame))
    history.return_value = frame
    assert engine._bar_dicts("TEST", since) == expected


@pytest.mark.parametrize("defect", [
    "off_grid", "nonfinite", "inconsistent", "after_expiry", "touch_first", "miss_first",
])
def test_monitor_rejects_whole_batch_then_recovers_once(provider, monkeypatch, defect):
    import database
    import stock_scanner

    engine, history = provider
    monkeypatch.setenv("STOCK_SCANNER_SIGNAL_VALIDITY_HOURS", "1")
    monkeypatch.setenv("STOCK_SCANNER_EXIT_STRATEGY", "single")
    monkeypatch.setattr(engine, "enqueue_telegram", Mock(return_value=False))
    database.init_database()
    with database.get_db_connection() as conn:
        conn.execute("INSERT INTO agents(name,token,cash) VALUES('us-stock-scanner','dummy',100000)")
    engine.initialize_runtime()
    engine.process_bar("TEST", dict(at="2026-09-28T13:25:00Z", open=102, high=103, low=101, close=102))
    with patch.object(engine, "now_z", return_value="2026-09-28T13:30:00Z"):
        signal = dict(ticker="TEST", company="Synthetic", action="BUY", entry=100, stop_loss=97,
                      confidence=.9, time_horizon="1-4 weeks", reason="Offline test")
        assert engine.record_signal(signal, {}, {}, {}, "offline")["status"] == "PENDING_ENTRY"

    def snapshot():
        with database.get_db_connection() as conn:
            return {table: [dict(row) for row in conn.execute(f"SELECT * FROM scanner_{table} ORDER BY 1")]
                    for table in ("orders", "signals", "trades", "fills", "accounts", "quotes", "price_cursors")}

    clean = candles(pd.date_range(START, periods=12, freq="5min"))
    if defect == "after_expiry":
        # No touch. Dropping the malformed row would expire the pending order.
        clean.loc[START + timedelta(hours=1)] = [101., 102., 101., 101.]
    else:
        clean.loc[clean.index[-1], "Low"] = 99  # First touch in the last bar before expiry.
    bad = clean.copy()
    if defect == "off_grid":
        times = list(bad.index)
        times[1] += pd.Timedelta("1ns")
        bad.index = pd.DatetimeIndex(times)
    elif defect == "nonfinite":
        bad.loc[bad.index[1], "Low"] = float("nan")
    elif defect == "inconsistent":
        bad.loc[bad.index[1], "High"] = 100
    elif defect in ("touch_first", "miss_first"):
        # Both rows are valid, but only one would trigger the pending entry.
        miss = clean.tail(1).assign(Low=101.)
        bad = pd.concat([clean, miss] if defect == "touch_first" else [clean.iloc[:-1], miss, clean.tail(1)])
    else:
        bad.loc[bad.index[-1], "Low"] = 0

    before = snapshot()
    history.return_value = bad
    result = stock_scanner.monitor_tracked_signals()
    assert result["bars"] == 0
    assert result["errors"] == ["TEST:ValueError"]
    assert snapshot() == before

    replay = clean.iloc[::-1]
    if defect in ("touch_first", "miss_first"):
        replay = pd.concat([replay, clean.tail(1)])  # Same touch twice counts once.
    history.return_value = replay
    result = stock_scanner.monitor_tracked_signals()
    assert result["bars"] == len(clean) and not result["errors"]
    recovered = snapshot()
    assert engine.parse_time(recovered["price_cursors"][0]["last_bar_at"]) == clean.index[-1]
    assert recovered["quotes"][0]["price"] == 101
    if defect == "after_expiry":
        assert recovered["orders"][0]["status"] == "expired"
        assert not recovered["fills"]
    else:
        assert recovered["orders"][0]["status"] == "filled"
        assert [row["fill_type"] for row in recovered["fills"]] == ["entry", "entry"]  # primary and shadow
        assert all(row["bar_at"] == "2026-09-28T14:25:00Z" for row in recovered["fills"])
    assert not stock_scanner.monitor_tracked_signals()["errors"]
    assert snapshot() == recovered
