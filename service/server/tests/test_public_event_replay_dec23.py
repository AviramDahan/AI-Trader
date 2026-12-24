"""Public source-only regressions. Times are UTC, never inferred event dates."""
import json
import pytest

from news_hourly_digest import _route
from news_publication_gate import decide
from news_publication_receipts import evidence, duplicate


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    for key, value in dict(AI_TRADER_OPERATION_MODE="news_only", TELEGRAM_CHAT_ID="-100123",
                           TELEGRAM_MARKET_NEWS_THREAD_ID="21",
                           TELEGRAM_COMPANY_REPORTS_RESULTS_ONLY_ENABLED="true",
                           TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED="true").items():
        monkeypatch.setenv(key, value)


def source(title, date="2026-12-23", excerpt=""):
    return dict(title=title, provider="yahoo_priority", scope="universe", quality_version=4,
                published_at=date+"T04:18:15Z", source_facts_json=json.dumps({"source_excerpt": excerpt}))


def test_reopen_device_history_after_38_hours():
    from datetime import datetime, timezone
    from unittest.mock import Mock
    from news_publication_receipts import history
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = {"value_json": json.dumps([
        dict(sent_at="2026-12-21T16:25:34.966619Z", structured=key)
        for key in ("device:one", "macro:one")])}
    assert len(history(conn, datetime(2026,12,23,6,2,tzinfo=timezone.utc))) == 1
    assert not history(conn, datetime(2026,12,24,6,2,tzinfo=timezone.utc))


def test_clearance_same_product_across_midnight():
    def proof(title, date="2026-12-23", ticker="GEHC", detail="", epoch=3):
        return evidence(source(title,date,detail), title, "market_news", [ticker], epoch)
    first = proof("GE HealthCare Wins FDA Clearance for Carestation 850 Anesthesia System", "2026-12-21")
    second = proof("GEHC Secures FDA Clearance for New Carestation 850 Anesthesia System", "2026-12-22")
    title = "GE HealthCare (GEHC) Gets FDA Clearance For Carestation 850 Anesthesia System"
    assert first and duplicate(second, [first]) and duplicate(proof(title), [first])
    assert duplicate(first, [proof(title)])
    for different in (proof(title.replace("850","860")), proof(title.replace("Clearance","Approval")),
                      proof(title, ticker="XYZ"), proof(title, epoch=4), proof(title, detail="Launch scheduled in June."),
                      proof("Correction: " + title), proof(title + " for use in children")):
        assert not duplicate(different, [first])


@pytest.mark.parametrize("kind", ["watchlist_news","stock_news","market_news"])
def test_actual_growth_in_hebrew(kind):
    record = source("Paychex (PAYX) Q2 2027 Earnings Call: EPS Up 3%", "2026-12-22")
    copy = "שיחת רווחי ה-Q2 2027 של Paychex (PAYX): רווח למניה עלה ב-3%"
    assert _route(record, kind, copy) == "company_report"
    from news_copy_evidence import copy_feedback
    assert not copy_feedback(record['title'], '', copy)
    for wrong in (copy.replace('עלה', 'ירד'), copy.replace('3%', '30%')):
        assert copy_feedback(record['title'], '', wrong)
    for future in ("תחזית רבעון שני: רווח למניה יעלה ב-3%", "Q2 צפי: רווח למניה עלה ב-3%"):
        assert _route(record, kind, future) != "company_report"


def test_program_authorization_is_not_completion():
    from news_event_selection import buyback_issuer
    title = "Example Corp Board Authorizes New $500 Million Share Repurchase Program"
    assert _route(source(title), "stock_news", "אושר") == "buyback_activity"
    expansion = "Synopsys Tops Up Share Buyback Capacity to Up to $2.50 Billion"
    assert _route(source(expansion), "stock_news", "הגדילה") == "buyback_activity"
    assert not buyback_issuer(title)  # never rewrite an authorization as completed
    for other in ("Example Considers Share Repurchase Program", "Treasury Authorizes Bond Buyback",
                  "Why Example Should Renew Its Stock Buyback Program", "Example Cancels Share Repurchase Program"):
        assert _route(source(other), "stock_news", "עדכון") != "buyback_activity"


@pytest.mark.parametrize("title", [
    "How One $100 Purchase of Western Digital (WDC) Grew to $1,448",
    "How Eli Lilly (LLY) Grew Revenue 39% as Drug Prices Fell 15%",
    "Iron Mountain (IRM) Raises Its Dividend 15% as Data Center Leasing Picks Up",
    "AbbVie (ABBV) Raises Its Dividend 5.2% as Humira Sales Fall 31%",
])
def test_undated_retrospective_without_current_event(title):
    assert decide(source(title), "stock_news").disposition == "hold"


def test_all_display_labels_normalize_body_spacing(monkeypatch):
    from telegram_topics import with_stock_impact, _STOCK_IMPACT_LABELS
    monkeypatch.setenv("TELEGRAM_STOCK_IMPACT_LABELS_ENABLED", "true")
    for impact in _STOCK_IMPACT_LABELS:
        header = with_stock_impact("עדכון", impact, subject="Issuer")
        assert not header.endswith("\n")
        for gap in ("\n", "\n\n", "\n\n\n"):
            body = "<i>פרטים</i>"
            assert with_stock_impact(header + gap + body, None) == header + "\n\n" + body
