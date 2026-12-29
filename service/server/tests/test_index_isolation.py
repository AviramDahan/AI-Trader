"""Offline index refresh exercises using the actual universe loader."""
import json
from unittest.mock import Mock

import pytest
import requests

import stock_scanner as scanner
from test_index_diagnostics import upstream


def test_peer_timeout_recovery_after_restart(upstream, monkeypatch):
    ok = upstream.return_value
    upstream.side_effect = [ok, requests.ReadTimeout(), ok, ok]
    with pytest.raises(requests.ReadTimeout):
        scanner.load_universe()
    assert not scanner.UNIVERSE_FILE.exists()
    monkeypatch.setattr(scanner.time, "time", lambda: 2000123)
    # A different session can use the on-disk result even after process state is lost.
    monkeypatch.setattr(scanner.requests, "Session", lambda: Mock(get=upstream))
    result = scanner.load_universe()
    assert [call.args[0] for call in upstream.call_args_list] == [
        scanner.SP500_URL, scanner.NASDAQ100_URL, scanner.NASDAQ100_URL]
    assert result.fetched_at == 2000000 and len(result) == 600
    assert json.loads(scanner.UNIVERSE_FILE.read_text())["observations"] == {
        "sp500": 2000000, "nasdaq100": 2000123}


@pytest.mark.parametrize("source", ["sp500", "nasdaq100"])
def test_previously_observed_peer_survives_other_source_failure(upstream, source):
    peer = "nasdaq100" if source == "sp500" else "sp500"
    scanner.settings()["universe"] = [peer]
    first = scanner.load_universe()
    original = scanner.UNIVERSE_FILE.read_bytes()
    scanner.settings()["universe"] = ["nasdaq100", "sp500"]
    upstream.reset_mock()
    upstream.side_effect = requests.ReadTimeout("offline")
    with pytest.raises(requests.ReadTimeout):
        scanner.load_universe()
    assert scanner.UNIVERSE_FILE.read_bytes() == original
    upstream.side_effect = None
    result = scanner.load_universe()
    url = scanner.SP500_URL if source == "sp500" else scanner.NASDAQ100_URL
    assert [c.args[0] for c in upstream.call_args_list] == [url, url]
    assert len(first) < len(result) == 600


def test_overlap_deterministic_and_cache_age(upstream, monkeypatch):
    rows = upstream.return_value.json.return_value["data"]["data"]["rows"]
    rows[0] = dict(symbol="s12", companyName="Alias", marketCap="12,000")
    first = scanner.load_universe()
    assert len(first) == 599
    assert first["S12"] == dict(symbol="S12", company="private", market_cap=12000,
                               indexes=["S&P 500", "Nasdaq-100"])
    monkeypatch.setattr(scanner.time, "time", lambda: 2086400)
    hit = scanner.load_universe()
    assert hit == first and not hit.fetched and hit.fetched_at == first.fetched_at
    assert upstream.call_count == 2


@pytest.mark.parametrize("fault", ["future", "wrong_source", "expired", "bad_date", "empty",
                                   "wrong_index", "bad_member", "broken", "missing_time"])
def test_bad_peer_never_promoted(upstream, fault):
    import index_cache

    upstream.side_effect = [upstream.return_value, requests.ReadTimeout()]
    with pytest.raises(requests.ReadTimeout):
        scanner.load_universe()
    path = index_cache.source_path(scanner.UNIVERSE_FILE, "sp500")
    data = json.loads(path.read_text())
    if fault == "future":
        data["fetched_at"] = data["observations"]["sp500"] = 2000001
    elif fault == "wrong_source":
        data["sources"] = [scanner.NASDAQ100_URL]
    elif fault == "expired":
        data["fetched_at"] = data["observations"]["sp500"] = 1913599
    elif fault == "bad_date":
        data["observations"]["sp500"] = 1999999
    elif fault == "empty":
        data["members"] = {}
    elif fault == "wrong_index":
        data["members"]["S0"]["indexes"] = ["Nasdaq-100"]
    elif fault == "bad_member":
        data["members"]["S0"]["company"] = None
    elif fault == "missing_time":
        del data["observations"]
    path.write_text("{" if fault == "broken" else json.dumps(data))
    upstream.side_effect = requests.ConnectTimeout()
    with pytest.raises(requests.ConnectTimeout):
        scanner.load_universe()
    assert upstream.call_args.args[0] == scanner.SP500_URL
    assert not scanner.UNIVERSE_FILE.exists()


def test_source_expires_while_peer_is_loading(upstream, monkeypatch):
    now = [2000000]
    monkeypatch.setattr(scanner.time, "time", lambda: now[0])
    def respond(url, **kwargs):
        if url == scanner.NASDAQ100_URL:
            now[0] += 86401
        return upstream.return_value
    upstream.side_effect = respond
    with pytest.raises(RuntimeError, match="expired"):
        scanner.load_universe()
    assert not scanner.UNIVERSE_FILE.exists()
    assert len(scanner.load_universe()) == 600
    assert upstream.call_count == 3 and upstream.call_args.args[0] == scanner.SP500_URL


def test_missing_source_identity_and_incomplete_legacy_cache(upstream):
    from test_index_diagnostics import seed

    seed(1)
    data = json.loads(scanner.UNIVERSE_FILE.read_text())
    for member in data["members"].values():
        member["indexes"] = ["S&P 500"]
    upstream.side_effect = requests.ReadTimeout()
    for urls in ([scanner.SP500_URL, scanner.NASDAQ100_URL], []):
        data["sources"] = urls
        scanner.UNIVERSE_FILE.write_text(json.dumps(data))
        with pytest.raises(requests.ReadTimeout):
            scanner.load_universe()
    assert upstream.call_count == 2


def test_duplicate_rows_cannot_satisfy_source_minimum(upstream):
    upstream.return_value.json.return_value = {"data": {"data": {"rows": [{"symbol": "AAA"}] * 100}}}
    with pytest.raises(RuntimeError, match="Incomplete normalized"):
        scanner.load_universe()
    assert not scanner.UNIVERSE_FILE.exists()


def test_concurrent_writer_cannot_clobber_snapshot(upstream):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    started, resume = Event(), Event()
    def delayed(url, **kwargs):
        started.set()
        assert resume.wait(5)
        return upstream.return_value
    upstream.side_effect = delayed
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(scanner.load_universe)
        try:
            assert started.wait(5)
            with pytest.raises(OSError):
                scanner.load_universe()
            assert not scanner.UNIVERSE_FILE.exists()
        finally:
            resume.set()
        assert future.result() == scanner.load_universe()
    assert upstream.call_count == 2


def test_failed_atomic_switch_retains_previous_and_reuses_parts(upstream, monkeypatch):
    import index_cache
    from test_index_diagnostics import seed

    seed(604801)
    before = scanner.UNIVERSE_FILE.read_bytes()
    replace = index_cache.os.replace
    def interrupted(src, dest):
        if dest == scanner.UNIVERSE_FILE:
            raise OSError("interrupted")
        replace(src, dest)
    with monkeypatch.context() as patch:
        patch.setattr(index_cache.os, "replace", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            scanner.load_universe()
    assert scanner.UNIVERSE_FILE.read_bytes() == before
    assert len(scanner.load_universe()) == 600
    assert upstream.call_count == 2


@pytest.mark.parametrize("bad", [None, {}, {"symbol": "?"}, {"symbol": "NAME", "companyName": 7}])
def test_malformed_row_not_hidden_by_other_members(upstream, bad):
    upstream.return_value.json.return_value["data"]["data"]["rows"][0] = bad
    with pytest.raises(ValueError):
        scanner.load_universe()
    assert not scanner.UNIVERSE_FILE.exists()


def test_limited_configuration_does_not_claim_two_sources(upstream):
    from datetime import datetime, timezone
    import sec_intelligence as sec
    from unittest.mock import patch, MagicMock
    scanner.settings()["universe"] = ["nasdaq100"]
    for result in (scanner.load_universe(), scanner.load_universe()):
        conn = MagicMock()
        with patch.object(sec, "get_db_connection", return_value=conn):
            sec.save_universe(result, {}, datetime.fromtimestamp(result.fetched_at, timezone.utc))
        args = conn.__enter__.return_value.execute.call_args.args[1]
        assert json.loads(args[2])["sources"] == ["nasdaq100"]
