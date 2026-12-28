"""National trade releases, from a synthetic Telegram input to a mocked send."""
from datetime import datetime, timedelta, timezone

import pytest

from news_macro_routing import is_macro_story
from telegram_presentation import telegram_text
from test_earnings_news_routing import dispatch
from test_news_au_unemployment import due, ingest, setup_news
from test_news_swiss_trade import source
from test_sec_public_editorial import isolated


WIRE = 'US ADVANCE GOODS TRADE BALANCE ACTUAL -162.7B (FORECAST -146.4B, PREVIOUS -149.68B) $MACRO|FJ'
EXPECTED = ('מאזן הסחר בסחורות של ארה״ב (אומדן ראשון): בפועל גירעון של 162.7 מיליארד'
            ' · צפי גירעון של 146.4 מיליארד · קודם גירעון של 149.68 מיליארד')


def test_original_route():
    assert is_macro_story(source(WIRE))


def test_actual_wire(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=120)
    assert ingest(WIRE, 2601, at) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    scanner_engine._ollama_json.assert_not_called()
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212
    assert data['text'] == telegram_text('📰 ' + EXPECTED)


@pytest.mark.parametrize('title', [
    'U.S. November Advance Goods Trade Balance: -162.7B',
    '🇨🇦 Canadian merchandise trade deficit widened to $3.1 billion',
    'United Kingdom: Trade in Goods Balance (Nov): -£3B',
    'Thailand trade surplus rose to USD 3.4 billion',
    'Japan final goods and services trade balance ACTUAL 42M',
    "New Zealand’s Nov 2026 goods trade deficit: 100M",
    'French services trade balance (Oct) −1.9B',
    'Australia Goods Trade Balance (May) Actual 3B',
    'Germany merchandise trade surplus at €19B',
    'US Advance Goods Trade Balance (Nov) Actual -2B',
])
def test_national_routes(title, monkeypatch):
    from news_hourly_digest import _route
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    assert is_macro_story(source(title))
    assert _route(source(title), 'market_news', 'עדכון') == 'macro_news'
    assert _route(source(title), 'watchlist_news', 'עדכון') == 'watchlist_news'


@pytest.mark.parametrize('title', [
    'US Goods Trade Balance Corp shares rise 3%',
    'Canada Merchandise Trade Deficit Ltd reports Q4 results',
    'US Advance Goods Trade Balance (AGTB) price target cut to $32',
    'Argus raises target on Acme to $125 from $115 after US goods trade balance',
    'Acme reports US goods trade deficit of $9M',
    'Italian shares gain after international trade balance actual 1.2B',
    'Advance Goods Trade Balance Actual -162B',
    'US Goods Trade Balance preview',
    'US Goods Trade Balance for Nova fell to $5B',
])
def test_issuer_or_unconfirmed(title):
    assert not is_macro_story(source(title))


@pytest.mark.parametrize('prefix, period', [
    ('Canada November 2026 Advance Goods Trade Balance', 'נובמבר 2026'),
    ('U.K. Merchandise Trade Balance (Mar)', 'מרץ'),
    ('Germany Goods Trade Balance Apr.', 'אפריל'),
])
def test_dated_mixed_signs(prefix, period):
    from news_public_facts import national_trade_copy, message_reason, UNGROUNDED
    row = source(prefix + ' ACTUAL −3.50B (FORECAST +42M, PREVIOUS 0M revised)')
    copy = national_trade_copy(row)
    assert period in copy
    assert 'בפועל גירעון של 3.50 מיליארד · צפי עודף של 42 מיליון · קודם (מתוקן) 0 מיליון' in copy
    assert message_reason(row, telegram_text(copy)) is None
    for a, b in [(period, ''), ('3.50', '3.05'), ('גירעון', 'עודף'), ('42 מיליון', '42 מיליארד'),
                 ('צפי', 'קודם'), ('3.50 מיליארד', '3.50מיליארד- למינוס')]:
        assert message_reason(row, copy.replace(a, b)) == UNGROUNDED


def test_missing_fields_and_currency():
    from news_public_facts import national_trade_copy
    assert national_trade_copy(source(WIRE)) == EXPECTED
    assert national_trade_copy(source('Japan goods trade deficit actual 5B (forecast -, previous 3M)')) == (
        'מאזן הסחר בסחורות של יפן: בפועל גירעון של 5 מיליארד · קודם גירעון של 3 מיליון')
    assert 'עודף של €5 מיליארד' in national_trade_copy(
        source('Germany goods trade surplus actual €5B (previous €3B)'))


@pytest.mark.parametrize('row', [
    source(WIRE, ' Revised from -100B'), source(WIRE.replace('162.7B', '162.7%')),
    source(WIRE.replace('162.7B', '162.7')), source(WIRE.replace('BALANCE', 'SURPLUS')),
    source(WIRE.replace('US ADVANCE', 'US Oct ADVANCE').replace('ACTUAL', '(Nov) ACTUAL')),
    dict(source(WIRE), scope='watchlist'), dict(source(WIRE), provider='yahoo_priority'),
])
def test_do_not_guess(row):
    from news_public_facts import national_trade_copy
    assert national_trade_copy(row) is None


def test_retained_malformed_copy(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    assert ingest(WIRE, 2602, datetime.now(timezone.utc) - timedelta(seconds=120)) == 1
    with isolated() as conn:
        conn.execute("UPDATE scanner_telegram_outbox SET message=? WHERE status='pending'",
                     ('📰 ' + EXPECTED.replace('גירעון של 162.7 מיליארד', '162.7מיליארד דולר- למינוס'),))
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_not_called()


@pytest.mark.parametrize('sign', ['-$', '$-', '−$', '$−', '- $'])
def test_both_sign_orders_and_retained_values(sign):
    from news_public_facts import UNGROUNDED, message_reason, national_trade_copy

    row = source(WIRE.replace('-', sign))
    expected = EXPECTED.replace('גירעון של ', 'גירעון של $')
    assert national_trade_copy(row) == expected
    assert not message_reason(row, telegram_text(expected))
    assert message_reason(row, telegram_text(expected.replace('149.68', '149.69'))) == UNGROUNDED


@pytest.mark.parametrize('bad', ['-$-', '$--', '-$+', '+$−'])
def test_duplicate_signs_never_render(bad):
    from news_public_facts import national_trade_copy
    assert national_trade_copy(source(WIRE.replace('-', bad))) is None
