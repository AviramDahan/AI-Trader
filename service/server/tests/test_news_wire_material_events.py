"""Synthetic dispatch only. No provider, language model or Telegram calls."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from news_publication_gate import decide, FLAG
from test_sec_public_editorial import isolated
from test_earnings_news_routing import dispatch

APPOINTMENT = 'Thai Airways appoints company veteran as first female CEO'
DETAIL = ('Thai Airways International on Friday appointed Varangkana Luerojvong, '
          'the head of its aviation business unit, as its new chief executive officer.')
OUTAGE = ('JUST IN: 🇮🇳 Bank of India hit by repeated cyberattacks, '
          'temporarily suspends online banking and mobile app transactions.')


@pytest.mark.parametrize('title,detail', [
    (APPOINTMENT, DETAIL),
    ('Example Motors appoints Jane Doe as new CEO', 'Example Motors appointed Jane Doe as its new CEO.'),
    (OUTAGE, ''),
    ('Example Bank hit by a cyberattack, suspends mobile banking.', ''),
])
def test_confirmed_wire(title, detail):
    row = dict(provider='telegram_channels', title=title, source_facts_json=json.dumps({'source_excerpt': detail}))
    assert decide(row, 'market_news').disposition in ('digest', 'direct')


@pytest.mark.parametrize('title,detail', [
    (APPOINTMENT.replace('company veteran', 'Jane Doe'), DETAIL),
    (APPOINTMENT, ''), (APPOINTMENT, DETAIL.replace('Thai Airways', 'Another Airline')),
    (APPOINTMENT, DETAIL.replace('appointed', 'may appoint')),
    (APPOINTMENT, DETAIL.replace('appointed', 'has not appointed')),
    (APPOINTMENT, DETAIL.replace('appointed', 'appointed in 2020')),
    (OUTAGE.replace('suspends', 'may suspend'), ''),
    (OUTAGE, 'The bank is investigating a possible breach as a precaution.'),
    ('National banks hit by cyberattacks this week.', ''),
    ('Company warns of possible cyberattacks affecting mobile banking.', ''),
    ('Synthetic confirms $80 million worth of corporate cash was hacked through a bug.', ''),
])
def test_insufficient_evidence(title, detail):
    row = dict(provider='telegram_channels', title=title, source_facts_json=json.dumps({'source_excerpt': detail}))
    assert decide(row, 'market_news').disposition in ('hold', 'review')


def test_appointment_to_market_once(isolated, dispatch, monkeypatch):
    from news_hourly_digest import queue_or_send
    import scanner_engine

    for name, value in {
        FLAG: 'true', 'AI_TRADER_OPERATION_MODE': 'news_only', 'TELEGRAM_CHAT_ID': '-100123',
        'TELEGRAM_MARKET_NEWS_THREAD_ID': '21', 'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true', 'NEWS_EVENTS_RUNTIME': 'false',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false', 'TELEGRAM_NEWS_NOT_BEFORE': '',
        'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true',
    }.items():
        monkeypatch.setenv(name, value)
    dispatch.post.return_value.json.return_value = {
        'ok': True, 'result': {'message_id': 905, 'chat': {'id': -100123}, 'message_thread_id': 21},
    }
    at = datetime.now(timezone.utc) - timedelta(seconds=2)
    stamp = at.isoformat().replace('+00:00', 'Z')
    shown = 'Thai Airways מינתה את Varangkana Luerojvong למנכ״לית החברה'
    with isolated() as conn:
        cur = conn.cursor()
        cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,
            provider,content_hash,analysis_status,source_facts_json) VALUES('fixture','market',?,'Synthetic',
            'https://example.test/',?,?,'telegram_channels',?,'public_translated',?)""",
            (APPOINTMENT, stamp, stamp, 'a' * 20, json.dumps({'source_excerpt': APPOINTMENT + '\n\n' + DETAIL})))
        story = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?', (cur.lastrowid,)).fetchone())
        key = f"market-news:{story['id']}:{story['content_hash']}"
        assert queue_or_send(cur, story, key, 'market_news', shown, at, title=shown)
        assert not queue_or_send(cur, story, key, 'market_news', shown, at, title=shown)
        conn.commit()
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    dispatch.post.assert_called_once()
    assert dispatch.post.call_args.kwargs['data']['message_thread_id'] == 21


def test_wire_rule_is_not_a_general_gate_override():
    row = dict(title=APPOINTMENT, source_facts_json=json.dumps({'source_excerpt': DETAIL}))
    assert not decide(dict(row, provider='yahoo_priority'), 'market_news').reason.startswith('automatic_review_ceo')
    assert not decide(dict(row, provider='telegram_channels'), 'stock_news').reason.startswith('automatic_review_ceo')
