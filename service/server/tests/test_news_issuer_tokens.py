from unittest.mock import patch

import pytest

import news_pipeline as pipeline
from news_hourly_digest import _market_headline_tickers
from test_news_editorial_resilience import feed, news


MOBILE = "T-Mobile Only Started Paying Dividends in 2023 and Has Already Raised Its Payout 80%"
SALE = "Gemini Space Station's Winklevoss Capital Agrees to Buy 1.18 Million Shares From Nasdaq"
OUTLOOK = "Microsoft Fell By 10% In 3 Months: Wells Fargo Expects 60% Growth From Here"


def labels(title, companies):
    with patch.object(pipeline, "_company_for_ticker", side_effect=lambda cur, t: companies[t]):
        return _market_headline_tickers(None, dict(title=title), list(companies))


def test_provider_related_set_is_not_the_issuer():
    companies = {"T": "AT&T", "TMUS": "T-Mobile US", "VZ": "Verizon"}
    assert labels(MOBILE, companies) == ["TMUS"]
    assert labels(MOBILE, {"T": "T", "TMUS": "T-Mobile US Inc.", "VZ": "VZ"}) == ["TMUS"]
    assert labels(OUTLOOK, {"AMZN": "Amazon", "GOOG": "Alphabet", "MSFT": "Microsoft", "NVDA": "Nvidia"}) == ["MSFT"]


def test_exchange_vs_selling_party():
    companies = {"NDAQ": "Nasdaq, Inc."}
    assert labels(SALE, companies) == ["NDAQ"]
    assert labels("Acme lists new shares on Nasdaq", companies) == []


@pytest.mark.parametrize("title", [
    "AT&T reports results", "$T jumps after guidance", "AT&T (T) expands fiber",
    "T shares rise", "T: Quarterly revenue rises", "AT&T and T-Mobile raise payouts",
])
def test_real_short_issuer(title):
    assert pipeline._headline_verifies_ticker("T", "AT&T Inc.", title)


@pytest.mark.parametrize("headline", [
    "T-Mobile raises guidance", "T‑Mobile raises guidance", "New deals at T-Mobile",
    "T. Rowe Price announces a dividend", "The firm isn't raising capital",
    "U.S. markets fall after results", "AT&T-Mobile merger speculation",
])
def test_initials_and_parts_are_not_symbols(headline):
    assert not pipeline._headline_verifies_ticker("T", "T", headline)


def test_unseen_compound_and_two_real_subjects():
    firms = {"X": "X", "XRL": "X-Retail UK PLC", "P": "Pioneer Inc."}
    assert labels("X‑Retail raises guidance", firms) == ["XRL"]
    assert labels("X-Retail and Pioneer announce merger", firms) == ["XRL", "P"]
    assert labels("X-Retailers report results", firms) == []
    assert labels("Pioneer starts trading on X-Retail", firms) == ["P"]
    assert labels("X shares climb 4%", firms) == ["X"]


def test_no_inferred_analyst_action_from_ambiguous_growth():
    from news_analyst_routing import is_analyst_update
    from news_analyst_presentation import source_target
    assert not is_analyst_update(OUTLOOK)
    assert source_target(OUTLOOK) is None


@pytest.mark.parametrize("symbol,issuer,broker,prior,new", [
    ("BR", "Broadridge Financial Solutions", "Raymond James", 230, 260),
    ("GNRC", "Generac Holdings", "UBS", 340, 360),
])
def test_positive_analyst_controls(symbol, issuer, broker, prior, new):
    from news_analyst_routing import is_analyst_update
    title = f"{broker} Raises Price Target on {issuer} to ${new} From ${prior}"
    assert is_analyst_update(title)
    assert pipeline._headline_verifies_ticker(symbol, issuer, title)


def test_missing_name_uses_only_fresh_local_identity(tmp_path, monkeypatch):
    import index_cache
    import stock_scanner as scanner
    import time
    from news_issuer_tokens import display_names
    monkeypatch.setattr(scanner, "UNIVERSE_FILE", tmp_path / "indexes.json")
    monkeypatch.setattr(scanner, "settings", lambda: {"universe": ["sp500"], "universe_cache_ttl": 3600})
    members = {f"Z{i}": dict(symbol=f"Z{i}", company=f"Brand {i}", indexes=["S&P 500"])
               for i in range(450)}
    members["TMUS"] = dict(symbol="TMUS", company="T-Mobile US", indexes=["S&P 500"])
    members["T"] = dict(symbol="T", company="AT&T Inc.", indexes=["S&P 500"])
    path = index_cache.source_path(scanner.UNIVERSE_FILE, "sp500")
    for age in (100, 3601, -300):
        at = time.time() - age
        index_cache.publish(path, dict(sources=[scanner.SP500_URL], observations={"sp500": at},
                                      fetched_at=at, members=members))
        assert labels(MOBILE, {"T": "T", "TMUS": "TMUS", "VZ": "VZ"}) == (["TMUS"] if age == 100 else [])
        if age == 100:
            assert labels("AT&T announces dividend", {"T": "T"}) == ["T"]
            assert labels("AT&T and T-Mobile announce merger", {"T": "T", "TMUS": "TMUS"}) == ["T", "TMUS"]
        names = {"Z1": "Supplied Name"}
        display_names(names)
        assert names == {"Z1": "Supplied Name"}


@pytest.mark.parametrize("queried", ["T", "TMUS"])
def test_yahoo_to_storage_and_market_label(feed, monkeypatch, queried):
    names = {"T": "AT&T", "TMUS": "T-Mobile US", "VZ": "Verizon"}
    item = dict(title=MOBILE, provider_tickers=list(names), url="https://example.test/dividend",
                publisher="24/7 Wall St.", published_at=feed.clock.isoformat())
    monkeypatch.setattr(pipeline, "_priority_tickers", lambda *a: ([(queried, names[queried])], {}, "fixture"))
    monkeypatch.setattr("news_events.yahoo_metadata.fetch_news", lambda *a, **k: [item])
    def local_names(values):
        values.update({t: names[t] for t in values})
    monkeypatch.setattr("news_issuer_tokens.display_names", local_names)
    items = pipeline._fetch_yahoo_priority({}, feed.clock)["items"]
    assert len(items) == 1 and items[0]["tickers"] == ["TMUS"]
    pipeline.ingest_items(items, feed.clock)
    stored = feed.rows("SELECT ticker,verified_tickers_json FROM scanner_news WHERE title=?", (MOBILE,))
    assert len(stored) == 1 and stored[0]["ticker"] == "TMUS"
    assert labels(MOBILE, names) == ["TMUS"]


def test_genuine_secondary_party_and_unknown_compound():
    from news_issuer_tokens import compound_subjects
    names = {"X": "X", "XRT": "X-Retail UK", "LP": "Lighthouse Partners"}
    item = dict(title="X-Retail and Lighthouse Partners sign joint agreement", provider_tickers=list(names))
    assert compound_subjects(item, "X", names) == ["XRT", "LP"]
    assert compound_subjects(dict(item, title="X-Ray announces earnings"), "X", names) is None


def test_ampersand_bound_to_company_tokens():
    names = {"T": "AT&T Inc.", "TMUS": "T-Mobile US", "VZ": "Verizon"}
    assert labels("Dividend growth at T-Mobile & Verizon accelerates", names) == ["TMUS", "VZ"]
    assert labels("AT&T and T-Mobile announce merger", names) == ["T", "TMUS"]
    assert labels("AT & T announces a new dividend", names) == ["T"]
    assert labels("AT&T-Mobile dispute continues", names) == []
    assert labels("P&G announces a new product", {"G": "G", "PG": "P&G Inc."}) == ["PG"]


def test_no_identity_no_guessing_from_ampersand(tmp_path, monkeypatch):
    import stock_scanner
    monkeypatch.setattr(stock_scanner, "UNIVERSE_FILE", tmp_path / "empty.json")
    assert labels("AT&T announces dividend", {"T": "T"}) == []
    assert labels("AT&T (T) announces dividend", {"T": "T"}) == ["T"]
    assert labels("Retailer R&T declares a dividend", {"T": "T"}) == []
