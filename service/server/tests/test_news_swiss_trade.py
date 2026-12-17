"""Standalone Swiss trade releases: explicit amounts, not an external truth oracle."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from news_public_facts import UNGROUNDED, message_reason, swiss_trade_copy
from telegram_presentation import telegram_text
from test_earnings_news_routing import dispatch
from test_news_au_unemployment import due, ingest, setup_news
from test_sec_public_editorial import isolated


WIRE = 'SWISS TRADE BALANCE ACTUAL 3,098M (FORECAST -, PREVIOUS 4,089M) $MACRO|FJ'
BAD = 'מאזן הסחר של שוויץ בפועל: 3 מיליון (תחזית: -, קודם: 4,089 מיליון)'


def source(title=WIRE, extra=''):
    return dict(provider='telegram_channels', scope='market', title=title,
                source_facts_json=json.dumps({'source_excerpt': title + extra}))


@pytest.mark.parametrize('actual,expected', [
    ('3,098M', '3,098 מיליון'), ('3098M', '3098 מיליון'), ('3.098B', '3.098 מיליארד'),
    ('3B', '3 מיליארד'), ('3M', '3 מיליון'), ('3.098M', '3.098 מיליון'),
    ('-3,098M', '-3,098 מיליון'), ('+3.0 B', '+3.0 מיליארד'), ('0M', '0 מיליון'),
])
def test_swiss_trade_uses_explicit_magnitude(isolated, dispatch, monkeypatch, actual, expected):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    title = WIRE.replace('3,098M', actual)
    at = datetime.now(timezone.utc) - timedelta(seconds=120)
    assert ingest(title, 901, at) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    scanner_engine._ollama_json.assert_not_called()
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212
    assert data['text'] == telegram_text(f'📰 מאזן הסחר של שווייץ: בפועל {expected} · קודם 4,089 מיליון')
    with isolated() as conn:
        assert conn.execute('SELECT title FROM scanner_news').fetchone()[0] == title
        for table in ('scanner_signals', 'scanner_orders', 'scanner_trades'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0


def test_distinct_units_and_unavailable_forecast_are_not_inferred():
    row = source('❗️ 🇨🇭 ' + WIRE.replace('FORECAST -', 'FORECAST 2.99B'), '\n(@test_wire)')
    copy = swiss_trade_copy(row)
    assert copy == 'מאזן הסחר של שווייץ: בפועל 3,098 מיליון · צפי 2.99 מיליארד · קודם 4,089 מיליון'
    assert message_reason(row, telegram_text(copy)) is None
    assert message_reason(row, copy.replace('2.99 מיליארד', '2.99 מיליון')) == UNGROUNDED
    assert message_reason(row, copy.replace('4,089', '4')) == UNGROUNDED
    assert message_reason(row, copy.replace('3,098', '-3,098')) == UNGROUNDED
    assert message_reason(row, copy.replace('3,098 מיליון', '3.098 מיליארד')) is None
    assert message_reason(source(), telegram_text(BAD)) == UNGROUNDED
    assert message_reason(source(WIRE.replace('3,098M', '3M')), BAD) is None


@pytest.mark.parametrize('row', [
    source('Correction: ' + WIRE), source('Shares rise after ' + WIRE),
    source(WIRE, '\nRevision: 3.5B'), source(WIRE, '\nSwiss exports rose 2%'),
    source(WIRE.replace('SWISS', 'ITALIAN')), source(WIRE.replace('3,098M', '3,09M')),
    source(WIRE.replace('3,098M', '3,098')), source(WIRE.replace('3,098M', '3M%')),
    source(WIRE.replace('BALANCE', 'BALANCE SA')), source(WIRE.replace('ACTUAL', 'PREVIEW')),
    dict(source(), provider='yahoo_priority'), dict(source(), scope='watchlist'),
])
def test_swiss_trade_falls_back_for_nonmatching_evidence(row):
    assert swiss_trade_copy(row) is None


def test_swiss_trade_rechecks_retained_amount_before_mock_send(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=120)
    assert ingest(WIRE, 902, at) == 1
    with isolated() as conn:
        conn.execute("UPDATE scanner_telegram_outbox SET message=? WHERE status='pending'", ('📰 ' + BAD,))
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_not_called()
    with isolated() as conn:
        row = conn.execute('SELECT status,last_error FROM scanner_telegram_outbox').fetchone()
        assert row['status'] == 'cancelled' and UNGROUNDED in row['last_error']


def test_swiss_trade_keeps_gate_review_for_unicode_minus(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    title = WIRE.replace('3,098M', '−3,098M')
    assert 'בפועל -3,098 מיליון' in swiss_trade_copy(source(title))
    at = datetime.now(timezone.utc) - timedelta(seconds=120)
    assert ingest(title, 903, at) == 0
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_not_called()
    with isolated() as conn:
        error = conn.execute('SELECT last_error FROM scanner_news_jobs').fetchone()[0]
        assert error.startswith('publication_gate_review:')
