import json
import logging
from unittest.mock import Mock

import pytest
import requests

import stock_scanner as scanner


@pytest.fixture
def upstream(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=scanner.LOG.name)
    monkeypatch.setattr(scanner, "UNIVERSE_FILE", tmp_path / "index.json")
    monkeypatch.setattr(scanner.time, "time", lambda: 2000000)
    config = dict(universe=["sp500", "nasdaq100"], universe_cache_ttl=86400)
    monkeypatch.setattr(scanner, "settings", lambda: config)
    session = Mock()
    monkeypatch.setattr(scanner.requests, "Session", lambda: session)
    response = Mock(status_code=200, text="private")
    response.json.return_value = {"data": {"data": {"rows": [{"symbol": f"N{i}"} for i in range(100)]}}}
    session.get.return_value = response
    frame = scanner.pd.DataFrame(dict(Symbol=[f"S{i}" for i in range(500)], Security="private"))
    monkeypatch.setattr(scanner.pd, "read_html", Mock(return_value=[frame]))
    return session.get


def trace(caplog):
    [line] = [m for m in caplog.messages if m.startswith("index_refresh ")]
    assert "private" not in line and "https:" not in line
    event = json.loads(line.split(" ", 1)[1])
    assert all(step["elapsed_ms"] >= 0 for step in event["steps"].values())
    return event


def seed(age):
    scanner.UNIVERSE_FILE.write_text(json.dumps(dict(fetched_at=2000000-age,
        members={f"T{i}": dict(symbol=f"T{i}", company="private", indexes=(
            ["S&P 500", "Nasdaq-100"] if i < 100 else ["S&P 500"])) for i in range(500)},
        sources=[scanner.SP500_URL, scanner.NASDAQ100_URL])))


@pytest.mark.parametrize("age,outcome", [(None, "miss"), (604801, "expired"), (-1, "future")])
def test_first_source_timeout(upstream, caplog, age, outcome):
    if age is not None:
        seed(age)
    err = requests.ConnectTimeout("https://private")
    upstream.side_effect = err
    with pytest.raises(requests.ConnectTimeout) as caught:
        scanner.load_universe()
    assert caught.value is err
    upstream.assert_called_once_with(scanner.SP500_URL, headers=upstream.call_args.kwargs["headers"], timeout=30)
    event = trace(caplog)
    assert not event["partial"] and event["result"] == "failed"
    steps = event["steps"]
    assert steps["cache"]["outcome"] == steps["fallback"]["outcome"] == outcome
    assert steps["cache"]["ttl_s"] == 86400 and steps["fallback"]["ttl_s"] == 604800
    assert steps["wikipedia_sp500"]["error"] == "connect_timeout"
    assert "nasdaq_nasdaq100" not in steps


@pytest.mark.parametrize("age", [604800, 604801])
def test_second_timeout_keeps_prior_observation_only_within_cap(upstream, caplog, age):
    seed(age)
    before = scanner.UNIVERSE_FILE.read_bytes()
    upstream.side_effect = [upstream.return_value, requests.ReadTimeout("private")]
    if age == 604800:
        result = scanner.load_universe()
        assert result.degraded and result.fetched_at == 2000000-age and len(result) == 500
    else:
        with pytest.raises(requests.ReadTimeout):
            scanner.load_universe()
    assert scanner.UNIVERSE_FILE.read_bytes() == before
    assert [c.args[0] for c in upstream.call_args_list] == [scanner.SP500_URL, scanner.NASDAQ100_URL]
    assert [c.kwargs["timeout"] for c in upstream.call_args_list] == [30, 30]
    event = trace(caplog)
    assert event["partial"] and event["result"] == ("degraded" if age == 604800 else "failed")
    steps = event["steps"]
    assert steps["fallback"]["represented_indexes"] == ["Nasdaq-100", "S&P 500"]
    assert steps["wikipedia_sp500"]["rows"] == 500
    assert steps["cache"]["age_s"] == age and steps["fallback"]["observed_at"] == 2000000-age
    assert steps["nasdaq_nasdaq100"]["error"] == "read_timeout"


@pytest.mark.parametrize("stage,error", [("status", "http"), ("decode", "invalid_data"), ("validate", "incomplete")])
def test_response_stage_redaction(upstream, caplog, stage, error):
    scanner.settings()["universe"] = ["nasdaq100"]
    response = upstream.return_value
    if stage == "status":
        response.status_code = 429
        response.raise_for_status.side_effect = requests.HTTPError("private")
    elif stage == "decode":
        response.json.side_effect = ValueError("private")
    else:
        response.json.return_value = {}
    with pytest.raises((requests.HTTPError, ValueError, RuntimeError)):
        scanner.load_universe()
    step = trace(caplog)["steps"]["nasdaq_nasdaq100"]
    assert step["stage"] == stage and step["error"] == error
    assert step["http"] == (429 if stage == "status" else 200)
    assert upstream.call_count == 1 and not scanner.UNIVERSE_FILE.exists()


def test_configured_provenance_and_quiet_hit(upstream, caplog):
    scanner.settings()["universe"] = ["nasdaq100"]
    fresh = scanner.load_universe()
    assert fresh.fetched and trace(caplog)["result"] == "fresh"
    assert json.loads(scanner.UNIVERSE_FILE.read_text())["sources"] == [scanner.NASDAQ100_URL]
    assert scanner.load_universe() == fresh
    assert upstream.call_count == 1
    assert len([s for s in caplog.messages if s.startswith("index_refresh ")]) == 1
