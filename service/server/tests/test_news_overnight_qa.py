"""Dec 24 Israel, retained English inputs. No invented event dates."""
from test_news_stock_display import public, story
from news_analyst_presentation import supported_symbols
from news_hourly_digest import _impact_article, render, _route
from news_publication_gate import decide
from news_copy_evidence import copy_feedback
import pytest

AVGO = 'Erste Upgrades Broadcom Stock to Buy on a $26 Billion AI Chip Forecast'
DIS = 'DIS Stock Surges To Over Four-Year Highs: Why These Three Analysts Have Hiked Price Targets On Disney'
YUM = 'Darden Raised Its Dividend 8% This Year While Yum Brands Raised Its Payout Less Than 6%'
ARES = 'Ares (ARES) Raised Its Dividend per Share by 21%. Investors Who Reinvested Earned 25% More in Quarterly Dividends'


@pytest.mark.parametrize('source', [
    'How One $43 Lam Research (LRCX) Dividend Grew to $673',
    'How Reinvesting Valero Energy (VLO) Dividends Increased Quarterly Income by 16% Without a Dividend Hike',
    ARES,
])
def test_undated_history(source):
    row = dict(story(source), provider="yahoo_priority", published_at="2026-12-23T23:38:21Z")
    assert decide(row, "stock_news").disposition == "hold"


def test_china(monkeypatch):
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '77')
    title = "China's local state-owned enterprises scrap $18bn in bond sales"
    assert _route(dict(title=title), 'market_news', '') == 'macro_news'
    assert _route(dict(title='Acme scraps $18bn in bond sales in China'), 'market_news', '') == 'market_news'


def test_analyst_origin():
    firms = {"AVGO": "Broadcom", "EBON": "Ebang International"}
    symbols = supported_symbols(AVGO,list(firms),firms.get)
    assert symbols == ["AVGO"]
    for title, ticker, shown, expected in [(AVGO,"AVGO",symbols,"העלאת דירוג"),(DIS,"DIS",["DIS"],"העלאת מחיר יעד")]:
        row = dict(story(title,ticker), analysis_status="analyzed")
        if ticker=="AVGO":
            row["verified_tickers_json"] = '["AVGO","EBON"]'
        article = _impact_article(row,dict(title=title,tickers=shown),"analyst_update",None,None)
        text = render("hourly",None,[article],single=True)
        assert expected in text and "EBON" not in text and "Hold" not in text


def test_dividend_comparison():
    from news_hourly_digest import _market_headline_tickers
    from unittest.mock import patch
    firms = {"DRI":"Darden Restaurants","UBER":"Uber","YUM":"Yum! Brands"}
    with patch("news_pipeline._company_for_ticker",side_effect=lambda cur,t:firms[t]):
        assert _market_headline_tickers(None,dict(title=YUM),list(firms)) == ["DRI","YUM"]


def test_completion():
    from news_event_selection import undated_completion
    title = 'Vertiv Holdings Co (VRT) Completed A 30MW AI Liquid Cooling Deployment In Mumbai'
    assert undated_completion(title, '')
    assert not undated_completion(title+' in October 2026', '')
    assert not undated_completion(title, 'Completed today.')


def test_reinvested():
    from news_copy_evidence import repair_reinvestment
    draft = dict(title_he="משקיעים ששקמו את הדיבידנדים")
    repair_reinvestment(ARES, draft)
    assert draft['title_he'] == "משקיעים שהשקיעו מחדש את הדיבידנדים"
    assert copy_feedback(ARES, "", "משקיעים ששקמו את הדיבידנדים")
    assert not copy_feedback(ARES, "", "משקיעים שהשקיעו מחדש את הדיבידנדים")


def test_no_inferred_prior_rating_or_price():
    from news_analyst_presentation import analyst_headline, analyst_change, rated_stock
    text = analyst_headline(AVGO, "שדרוג ל-Buy")
    assert "Erste" in text and "Hold" not in text
    assert not rated_stock(AVGO.replace("Upgrades","May Upgrade"))
    assert analyst_change(DIS, "OTHER") not in ("target_up","target_down")
    assert analyst_change(DIS.replace("Hiked","Discussed"), "DIS") not in ("target_up","target_down")
    assert not copy_feedback("Other news", "", "משקיעים ששקמו את הדיבידנדים")


def test_comparison_without_unique_match():
    from news_hourly_digest import _market_headline_tickers
    from unittest.mock import patch
    firms = {"AAA":"Darden Industries","DRI":"Darden Restaurants","YUM":"Yum! Brands"}
    with patch("news_pipeline._company_for_ticker", side_effect=lambda cur,t:firms[t]):
        assert _market_headline_tickers(None,dict(title=YUM),list(firms)) == ["YUM"]
