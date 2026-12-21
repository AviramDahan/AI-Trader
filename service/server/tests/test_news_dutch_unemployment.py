"""Standalone Dutch unemployment wires, isolated database and mocked Telegram."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from news_hourly_digest import _route
from news_macro_release_groups import WINDOW, parse, public_release
from news_macro_routing import is_macro_story
from test_earnings_news_routing import dispatch
from test_news_au_unemployment import due, ingest, setup_news
from test_sec_public_editorial import isolated


ACTUAL = 'DUTCH UNEMPLOYMENT RATE SA ACTUAL 4.2% (FORECAST -, PREVIOUS 4.0%) $MACRO|FJ'
DATED = 'Dutch November unemployment rate at 4.2%: CBS|FJ'


def test_dutch_release_preserves_only_explicit_fields(monkeypatch):
    actual = parse(ACTUAL, ACTUAL)
    dated = parse(DATED, DATED)
    assert actual.figures['nl_rate'] == ('4.2%', '', '4.0%', '')
    assert not actual.period and actual.edition == 'בניכוי עונתיות'
    assert dated.period == 'nov' and not dated.edition
    assert dated.figures['nl_rate'] == ('4.2%', '', '', '')
    decorated = '❗️ BREAKING: 🇳🇱 ' + ACTUAL.replace(' SA ', ' (SA) ').replace('FORECAST -', 'FORECAST 4.1%')
    assert parse(decorated, decorated + '\n(@synthetic_wire)').figures['nl_rate'][1] == '4.1%'
    facts = dict(title=ACTUAL, source_excerpt=ACTUAL)
    assert not public_release(dict(provider='yahoo_priority', scope='market'), facts)
    import news_publication_gate
    monkeypatch.setattr(news_publication_gate, 'decide', Mock(return_value=Mock(disposition='hold')))
    assert not public_release(dict(provider='telegram_channels', scope='market'), facts)


@pytest.mark.parametrize('title', [
    'Shares rise after ' + DATED,
    'Correction: ' + ACTUAL,
    ACTUAL + ' could lift the euro',
    ACTUAL.replace('ACTUAL', 'FORECAST'),
    ACTUAL.replace('4.2%', '4.2'),
    ACTUAL.replace('4.2%', '100.1%'),
    ACTUAL.replace('4.0%', '4.0M'),
    ACTUAL.replace('FORECAST -', 'FORECAST 4.1'),
    ACTUAL.replace('RATE SA', 'RATE NSA'),
    ACTUAL.replace('UNEMPLOYMENT', 'PARTICIPATION'),
    DATED.replace(' at ', ' expected at '),
    DATED.replace('November', 'Q4'),
    'Dutch Unemployment Rate SA Holdings announces results',
])
def test_dutch_subject_is_not_a_general_country_keyword(title):
    assert not is_macro_story(dict(title=title))


@pytest.mark.parametrize('extra', ['\nInvestor commentary', '\nDutch participation rate 75%', '\nRevision: 4.1%'])
def test_dutch_uses_full_retained_source_not_translation(monkeypatch, extra):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    row = dict(title=ACTUAL, source_facts_json=json.dumps({'source_excerpt': ACTUAL + extra}))
    assert _route(row, 'market_news', 'שיעור האבטלה בהולנד בפועל 4.2%') == 'market_news'


@pytest.mark.parametrize('first,second,dispatched', [
    (ACTUAL, DATED, False),
    (DATED, ACTUAL, False),
    (ACTUAL, DATED, True),
])
def test_dutch_wires_send_one_macro_notice(isolated, dispatch, monkeypatch, first, second, dispatched):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=150)
    assert ingest(first, 501, at) == 1
    if dispatched:
        assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert ingest(second, 502, at + timedelta(seconds=120)) == 0
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == int(not dispatched)
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212
    assert data['text'].count('4.2%') == data['text'].count('4.0%') == 1
    assert 'צפי' not in data['text'] and 'בניכוי עונתיות' in data['text']
    with isolated() as conn:
        assert conn.execute('SELECT COUNT(*) FROM scanner_news').fetchone()[0] == 2
        rows = conn.execute("SELECT message FROM scanner_telegram_outbox WHERE status='sent'").fetchall()
        assert len(rows) == 1
        period = '' if dispatched else ' · נובמבר · לפי CBS'
        assert rows[0]['message'] == (f'📰 שוק העבודה בהולנד{period} · בניכוי עונתיות\n'
                                      'אבטלה: בפועל 4.2% · קודם 4.0%')
        for table in ('scanner_signals', 'scanner_orders', 'scanner_trades'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0


@pytest.mark.parametrize('first,second,delay', [
    (ACTUAL, DATED.replace('4.2%', '4.21%'), 10),
    (ACTUAL, ACTUAL.replace('4.0%', '4.01%'), 10),
    (DATED, DATED.replace('November', 'October'), 10),
    (ACTUAL, DATED, int(WINDOW.total_seconds()) + 1),
])
def test_dutch_keeps_distinct_readings(isolated, dispatch, monkeypatch, first, second, delay):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=delay + 10)
    assert ingest(first, 503, at) == 1
    assert ingest(second, 504, at + timedelta(seconds=delay)) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 2
    assert [call.kwargs['data']['message_thread_id'] for call in dispatch.post.call_args_list] == [212, 212]
