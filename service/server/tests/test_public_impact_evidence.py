import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from news_stock_display import display_impact


@pytest.fixture(autouse=True)
def public(monkeypatch):
    monkeypatch.setenv("AI_TRADER_OPERATION_MODE", "news_only")
    monkeypatch.setenv("STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED", "true")
    monkeypatch.setenv("STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED", "false")
    monkeypatch.setenv("TELEGRAM_STOCK_IMPACT_LABELS_ENABLED", "true")


@pytest.mark.parametrize("title,expected", [
    ("Example Wins FDA Clearance for Device A", "positive"),
    ("Example Receives FDA Approval for Drug B", "positive"),
    ("Example Fails to Win FDA Clearance for Device A", None),
    ("Example Wins FDA Clearance for Device A but cuts guidance", None),
    ("Example Wins FDA Clearance for Rival", None),
    ("Example Wins Up to $135 Million US Army Contract for Guam Defense System", "positive"),
    ("Example Wins $95 Million US Army Contract to Develop Mobile Surveillance System", "positive"),
    ("Example Wins $95 Million US Army Contract Bid Protest", None),
    ("Example Unit Wins $134.1 Million US Army Contract", "positive"),
    ("Example Wins $95 Million US Army Contract, Cuts Outlook", None),
    ("Example (XYZ) Raises Regular Quarterly Dividend 150%", "positive"),
    ("Example (XYZ) Raises Regular Quarterly Dividend 0%", None),
    ("Example Announces Increase in Cash Dividend", "positive"),
    ("Example Announces Decrease in Quarterly Dividend", "negative"),
    ("Example Announces Increase in Dividend Yield", None),
    ("Example Loses UK Court Fight Over 10% Revenue Penalty Rules", "negative"),
    ("Example (XYZ) Q2 2027 Earnings Call: Revenue Down 11%", "negative"),
    ("Example (XYZ) Q2 2027 Earnings Call: Revenue Down 0%", None),
    ("Example (XYZ) Q2 2027 Earnings Call: Revenue Down 11% But Profit Up 20%", None),
    ("Other (XYZ) Rival Wins FDA Clearance for Device A", None),
    ("Example Raises 2027 Outlook After Revenue Climbs on Accelerating Demand", "positive"),
    ("Example to Pay $59 Million to Settle Allegations It Failed to Protect Customer Data", "negative"),
    ("Example to Pay $59 Million to Acquire ABC", None),
    ("Other Wins FDA Clearance for Device A", None),
    ("Example, Inc. Reports Record Results for the First Quarter of Fiscal 2027", "positive"),
    ("Example Reports Record Losses for the First Quarter of Fiscal 2027", None),
    ("Example Faces Export Control Risks, Favorable Supply-Demand Dynamics, Bank Says", "mixed"),
    ("Example to pay $1 billion, let schools opt out of AI mode in FTC settlement", "negative"),
    ("Example to pay $1 billion if FTC settlement is approved", None),
    ("Example Reports Record Results for Q2 but warns on outlook", None),
])
def test_direction(title, expected):
    row = dict(title=title, company="Example Inc.", scope="universe", verified_tickers_json='["XYZ"]')
    assert display_impact(row, {"XYZ"}, None) == expected


@pytest.mark.parametrize("title,expected", [
    ("Broker Adjusts Price Target on Zebra Technologies to $425 From $455", "🔴 הורדת מחיר יעד · Zebra Technologies"),
    ("Broker Adjusts Parker-Hannifin Price Target to $1,260 From $1,180", "🟢 העלאת מחיר יעד · Parker-Hannifin"),
    ("Broker Cuts Micron Price Target to $540 on Peak Cycle Fears", "🔴 הורדת מחיר יעד · Micron"),
    ("Broker Initiates Danaher at Buy With $275 Price Target", "🟢 תחילת סיקור בהמלצה חיובית · Danaher"),
    ("Broker Upgrades Morgan Stanley to Market Perform From Underperform", "🟢 העלאת דירוג · Morgan Stanley"),
    ("Broker Adjusts Price Target on Zebra to $425 From €455", "⚪"),
    ("Broker Adjusts Price Target on Zebra and Acme to $425 From $455", "⚪"),
    ("Broker Cuts Micron Price Target to $540 From $500", "⚪"),
    ("Broker cuts Example price target 39% ahead of earnings", "🔴 הורדת מחיר יעד · Example"),
    ("Broker cuts Example price target 0% ahead of earnings", "⚪"),
    ("Broker May Cut Micron Price Target to $540", "⚪"),
    ("Broker Adjusts Micron Price Target to $540", "⚪"),
    ("Broker Upgrades Acme to Sell From Buy", "⚪"),
    ("Broker Adjusts Acme Price Target to $42 From $30, Cuts Rating", "⚪"),
])
@pytest.mark.parametrize("single", [True, False])
def test_named_analyst_render(title, expected, single):
    from datetime import datetime, timezone
    from news_hourly_digest import render, _impact_article
    article = dict(tickers=["BRK", "XYZ"], title="עדכון אנליסטים")
    row = dict(title=title, verified_tickers_json=json.dumps(article["tickers"]),
               analysis_status="analyzed", scope="universe", sentiment="unclear")
    decorated = _impact_article(row, article, "analyst_update", False, None)
    text = render("hourly", datetime.now(timezone.utc), [decorated], single=single)
    assert expected in text
    watched = _impact_article(dict(row, scope="watchlist"), article, "analyst_update", False, None)
    assert watched == decorated
    from telegram_topics import with_stock_impact
    assert with_stock_impact(text, None) == text
    assert article == dict(tickers=["BRK", "XYZ"], title="עדכון אנליסטים")
    for dest, increment in [("market_news", False), ("analyst_update", True)]:
        other = _impact_article(row, article, dest, increment, None)
        assert "⚪" in render("hourly", datetime.now(timezone.utc), [other], single=single)
