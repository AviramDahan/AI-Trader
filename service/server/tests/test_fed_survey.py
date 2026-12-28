"""FinancialJuice wire -> isolated intake and outbox -> mocked Telegram."""
from datetime import datetime, timedelta, timezone

import pytest

from news_hourly_digest import _route
from news_macro_routing import is_macro_story
from news_public_facts import message_reason, UNGROUNDED
from telegram_presentation import telegram_text
from test_earnings_news_routing import dispatch
from test_news_au_unemployment import due, ingest, setup_news
from test_news_swiss_trade import source
from test_sec_public_editorial import isolated

WIRE = 'DALLAS FED MFG. BUS. INDEX ACTUAL -1.9 (FORECAST 5, PREVIOUS 6.80) $MACRO|FJ'
COPY = 'מדד הפעילות העסקית בתעשייה של הפד בדאלאס: בפועל -1.9 · צפי 5 · קודם 6.80'


def test_reported_route(monkeypatch):
    from news_events.macro_rules import reported_activity_release
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    assert reported_activity_release(WIRE)
    assert _route(source(WIRE), 'market_news', COPY) == 'macro_news'


def test_dallas_once(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=120)
    assert ingest(WIRE, 2611, at) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    scanner_engine._ollama_json.assert_not_called()
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212
    assert data['text'] == telegram_text('📰 ' + COPY)


@pytest.mark.parametrize('series, expected', [
    ('Philadelphia Federal Reserve Manufacturing Activity Survey', 'בפילדלפיה'),
    ('Richmond Fed Manufacturing Index', 'בריצ׳מונד'),
    ('KC Fed Manufacturing Composite Index', 'בקנזס סיטי'),
    ('Federal Reserve Bank of Chicago National Activity Index', 'הפעילות הלאומית'),
    ('NY Fed Empire State Manufacturing Index', 'אמפייר סטייט'),
    ('Empire State Manufacturing Survey', 'אמפייר סטייט'),
    ('US Dallas Fed Services Activity Index', 'בשירותים'),
    ('Philly Fed Business Outlook Survey', 'סקר התחזית העסקית'),
])
def test_survey_family(series, expected, monkeypatch):
    from news_fed_survey import survey_copy
    from news_quality import source_facts

    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    row = source(series + ' (December) Actual −0.75 (estimate +0.10; prev -2.00)')
    copy = survey_copy(row, source_facts(row))
    assert expected in copy and 'דצמבר: בפועל -0.75 · צפי +0.10 · קודם -2.00' in copy
    assert _route(row, 'market_news', copy) == 'macro_news'
    assert _route(row, 'watchlist_news', copy) == 'watchlist_news'
    assert not message_reason(row, telegram_text(copy))


@pytest.mark.parametrize('title', [
    'Vietnam industrial production actual 7.5% (forecast 7.0%, previous 7.1%)',
    'German business confidence index actual 90 (forecast 89, previous 88)',
    'Mexico consumer confidence index actual 40 (forecast 41, previous 39)',
    'Kenya Manufacturing PMI actual 51 (forecast 52, previous 50)',
])
def test_national_actual(title):
    assert is_macro_story(source(title))


@pytest.mark.parametrize('title', [
    WIRE.replace('DALLAS FED', 'ACME FED'),
    WIRE.replace('ACTUAL -1.9', 'FORECAST -1.9'),
    WIRE.replace('INDEX', 'INDEX LLC'),
    WIRE.replace('INDEX', 'INDEX ETF'),
    WIRE.replace('-1.9', '-1.9%'),
    'Dallas Fed CEO says the company could expand',
    'Acme shares fall after ' + WIRE,
    'Acme industrial production actual 7.5% (forecast 7.0%, previous 7.1%)',
    'US Acme business confidence index actual 90 (forecast 89, previous 88)',
    'German business confidence index shares gain 4%',
    'Acme Dallas Fed manufacturing survey price target cut to $100',
    'Dallas Fed Manufacturing Index Actual 3.2 (Forecast 5, Previous 3.5) boosts Acme shares',
])
def test_no_company_or_forecast_promotion(title, monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    assert not is_macro_story(source(title))
    assert _route(source(title), 'market_news', 'חדשות שוק') == 'market_news'


@pytest.mark.parametrize('title', [
    'Barclays Raises Price Target on Pinnacle West Capital to $102 From $94',
    'Argus Raises Price Target on Ulta Beauty to $715 From $600, Maintains Buy Rating',
    'Argus Raises Price Target on Edwards Lifesciences to $125 From $115, Maintains Buy Rating',
])
def test_analyst_destination(title, monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED', 'true')
    monkeypatch.setenv('TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED', 'true')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    assert _route(dict(source(title), provider='yahoo_priority'), 'stock_news', 'עדכון יעד') == 'analyst_update'


def test_no_borrowed_date_or_invented_consensus():
    from news_fed_survey import survey_copy
    from news_quality import source_facts

    row = source(WIRE.replace('FORECAST 5', 'FORECAST -'))
    assert survey_copy(row, source_facts(row)) == COPY.replace(' · צפי 5', '')
    extra = source(WIRE, ' Revised previous value 6.2')
    assert survey_copy(extra, source_facts(extra)) is None
    for old, new in [('-1.9', '1.9'), ('6.80', '6.08'), ('צפי', 'קודם'), ('5', '5%')]:
        assert message_reason(source(WIRE), telegram_text(COPY.replace(old, new))) == UNGROUNDED


def test_revalidate_before_dispatch(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    assert ingest(WIRE, 2612, datetime.now(timezone.utc) - timedelta(seconds=120)) == 1
    with isolated() as conn:
        conn.execute("UPDATE scanner_telegram_outbox SET message=? WHERE status='pending'",
                     ('📰 ' + COPY.replace('-1.9', '1.9'),))
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_not_called()
