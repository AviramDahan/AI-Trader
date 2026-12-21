"""News-only relay consolidation; mock Telegram and never call a model."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from test_earnings_news_routing import dispatch
from test_sec_public_editorial import isolated
from news_macro_release_groups import COLLECT_FOR, combine, parse, public_release


POLL = 'Australia Nov unemployment rate rises 4.8%, seasonally adjusted (Poll: 4.9%)|FJ'
ACTUAL = '❗ AUSTRALIAN UNEMPLOYMENT RATE ACTUAL 4.8% (FORECAST 4.9%, PREVIOUS 4.9%) $MACRO|FJ'


def test_au_unemployment_retains_only_explicit_evidence():
    dated = parse(POLL, POLL + '\n(@synthetic_wire)')
    relay = parse(ACTUAL, ACTUAL)
    emoji = ACTUAL.replace('❗', '❗️')
    assert parse(emoji, emoji) == relay
    assert dated.period == 'nov' and dated.figures['au_rate'] == ('4.8%', '4.9%', '', '')
    assert not relay.period and not relay.edition and not relay.year
    assert combine(dated.figures, relay.figures)[0] == relay.figures
    assert not parse(POLL, POLL + '\nAustralia participation rate 66.5%')
    assert not parse(ACTUAL, ACTUAL + '\nRevision: 5.0%')
    assert not public_release(dict(provider='yahoo_priority', scope='market'),
                              dict(title=POLL, source_excerpt=POLL))


@pytest.mark.parametrize('title', [
    POLL.replace('seasonally adjusted', 'unadjusted'),
    POLL.replace('seasonally adjusted', 'trend'),
    POLL.replace('rises', 'expected to rise'),
    POLL.replace('4.8%', '4.8'),
    POLL.replace('4.8%', '100.1%'),
    POLL.replace('Australia', 'Canada'),
    ACTUAL.replace('UNEMPLOYMENT', 'PARTICIPATION'),
    ACTUAL.replace('UNEMPLOYMENT RATE', 'EMPLOYMENT CHANGE'),
    ACTUAL.replace('PREVIOUS 4.9%', 'PREVIOUS 4.8%, REVISION 4.9%'),
    'Correction: ' + ACTUAL,
    'Shares rise after ' + POLL,
])
def test_au_unemployment_keeps_other_stories_out_of_the_group(title):
    assert parse(title, title) is None


def setup_news(monkeypatch, session):
    import scanner_engine

    for name, value in {
        'AI_TRADER_OPERATION_MODE': 'news_only', 'TELEGRAM_CHAT_ID': '-100123',
        'TELEGRAM_MACRO_NEWS_THREAD_ID': '212', 'TELEGRAM_NEWS_NOT_BEFORE': '',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
        'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': 'true',
        'TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED': 'true',
        'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true',
        'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true',
        'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true',
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError('No model calls')))
    session.post.return_value.json.return_value = {
        'ok': True, 'result': {'message_id': 220, 'chat': {'id': -100123}, 'message_thread_id': 212}}


def ingest(text, message_id, at):
    import news_pipeline
    from telegram_news_reader import message_item

    msg = SimpleNamespace(message=text, id=message_id, date=at)
    item = message_item(msg, 'synthetic_wire', at)
    assert news_pipeline.ingest_items([item], at)['inserted'] == 1
    result = news_pipeline.analyze_news_jobs(at=at)
    assert result['analyzed'] == 1 and not result['errors'], result
    assert news_pipeline.ingest_items([item], at)['duplicates'] == 1
    return result['alerts']


def due(connect, status):
    with connect() as conn:
        conn.execute("UPDATE scanner_telegram_outbox SET next_attempt_at='2000-01-01T00:00:00Z' WHERE status=?",
                     (status,))


@pytest.mark.parametrize('reverse', [False, True])
def test_unemployment_relays_send_one_neutral_notice_even_after_retry(isolated, dispatch, monkeypatch, reverse):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=20)
    first, second = (ACTUAL, POLL) if reverse else (POLL, ACTUAL)
    assert ingest(first, 201, at) == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    assert ingest(second, 202, at + timedelta(seconds=7)) == 0
    assert not dispatch.post.called
    with isolated() as conn:
        assert conn.execute("SELECT COUNT(*) FROM scanner_news").fetchone()[0] == 2
        rows = conn.execute("SELECT message FROM scanner_telegram_outbox WHERE status='pending'").fetchall()
        assert len(rows) == 1
        assert rows[0]['message'] == ('📰 שוק העבודה באוסטרליה · נובמבר · בניכוי עונתיות\n'
                                      'שיעור האבטלה: בפועל 4.8% · צפי 4.9% · קודם 4.9%')
    dispatch.post.side_effect = [requests.ConnectTimeout(), dispatch.post.return_value]
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox() == {'sent': 0, 'failed': 1}
    due(isolated, 'retry')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    assert dispatch.post.call_count == 2
    assert dispatch.post.call_args_list[0].kwargs['data'] == dispatch.post.call_args_list[1].kwargs['data']
    assert dispatch.post.call_args.kwargs['data']['message_thread_id'] == 212
    with isolated() as conn:
        assert conn.execute("SELECT COUNT(*) FROM scanner_telegram_outbox WHERE status='sent'").fetchone()[0] == 1
        for table in ('scanner_trades', 'scanner_orders', 'scanner_signals'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0


@pytest.mark.parametrize('first,second,delay', [
    (POLL, POLL.replace('Nov', 'Oct'), 7),
    (POLL.replace('Nov', 'Nov 2025'), POLL.replace('Nov', 'Nov 2026'), 7),
    (POLL, ACTUAL.replace('4.8%', '4.81%'), 7),
    (ACTUAL, ACTUAL.replace('PREVIOUS 4.9%', 'PREVIOUS 5.0%'), 7),
    (ACTUAL, POLL.replace('Poll: 4.9%', 'Poll: 4.7%'), 7),
    (POLL, ACTUAL, int(COLLECT_FOR.total_seconds()) + 1),
])
def test_unemployment_does_not_hide_other_periods_or_conflicts(isolated, dispatch, monkeypatch, first, second, delay):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=delay + 2)
    assert ingest(first, 301, at) == 1
    assert ingest(second, 302, at + timedelta(seconds=delay)) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 2
    assert [call.kwargs['data']['message_thread_id'] for call in dispatch.post.call_args_list] == [212, 212]


def test_independent_inflation_reading_with_the_same_numbers_still_posts(isolated, dispatch, monkeypatch):
    import news_pipeline
    import scanner_engine
    from news_quality import PUBLIC_EDITORIAL_VERSION
    from telegram_news_reader import message_item

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=20)
    assert ingest(POLL, 401, at) == 1
    at += timedelta(seconds=7)
    other = SimpleNamespace(id=402, date=at, message='Australia Inflation Nov: 4.8% (prev 4.9%)')
    assert news_pipeline.ingest_items([message_item(other, 'synthetic_wire', at)], at)['inserted'] == 1

    def translated(rows):
        return [dict(id=row['id'], title_he='האינפלציה באוסטרליה בנובמבר: 4.8% (קודם 4.9%)',
                     summary_he='', interpretation_he='', quality_version=PUBLIC_EDITORIAL_VERSION,
                     related=True, _public_translation_only=True) for row in rows]

    assert news_pipeline.analyze_news_jobs(at=at, analyzer=translated)['alerts'] == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 2
    posts = [call.kwargs['data'] for call in dispatch.post.call_args_list]
    assert [p['message_thread_id'] for p in posts] == [212, 212]
    assert 'האבטלה' in posts[0]['text'] and 'האינפלציה' in posts[1]['text']
