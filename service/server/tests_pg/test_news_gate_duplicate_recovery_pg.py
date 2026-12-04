"""Phase 1 regression using actual queue and peer queries, with synthetic rows."""
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize('prior_delivery', [None, 'sent', 'pending', 'cancelled', 'digest_pending', 'digest_cancelled'])
def test_editorial_review_reservation_is_not_a_delivery(pg, monkeypatch, prior_delivery):
    import database
    import news_quality
    import scanner_engine
    from news_hourly_digest import queue_or_send

    for key, value in {
        'AI_TRADER_OPERATION_MODE': 'news_only',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
        'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': 'true',
        'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true',
        'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true',
        'TELEGRAM_CHAT_ID': '-1009876',
        'TELEGRAM_MARKET_NEWS_THREAD_ID': '21',
        'TELEGRAM_STOCK_NEWS_THREAD_ID': '21',
        'TELEGRAM_DIRECTIONAL_STOCK_NEWS_ENABLED': 'false',
        'NEWS_EVENTS_RUNTIME': 'false',
    }.items():
        monkeypatch.setenv(key, value)
    at = datetime(2026, 12, 5, 10, 20, tzinfo=timezone.utc)
    stamp = at.isoformat().replace('+00:00', 'Z')
    prior_title = 'Cedar Bio Provides Update on Novera Regulatory Timeline'
    corrected_title = 'Cedar Bio Expects Delay in US Novera Submission for Lymphoma Treatment'
    with database.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE ne_control SET mode='phase1',not_before='' WHERE id=1")
        for sample, title in [('vague', prior_title), ('detailed', corrected_title)]:
            cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,provider,
                published_at,fetched_at,content_hash,analysis_status)
                VALUES(?,'universe',?,'Sample',?,'yahoo_priority',?,?,?,'analyzed')""",
                (sample, title, f'https://example.test/{sample}', stamp, stamp, 'b'*20 if sample=='vague' else 'c'*20))
        prior, candidate = map(dict, cur.execute('SELECT * FROM scanner_news ORDER BY id').fetchall())
        cur.execute("""INSERT INTO scanner_news_jobs(news_id,status,attempts,next_attempt_at,created_at,updated_at)
                       VALUES(?,'done',1,?,?,?)""", (prior['id'], stamp, stamp, stamp))
        prior['job_id'] = cur.execute('SELECT id FROM scanner_news_jobs').fetchone()['id']
        cur.execute("""INSERT INTO scanner_news_broadcast_alerts(news_id,channel,ticker,event_version,created_at)
                       VALUES(?,'stock','CEDR',?,?)""", (prior['id'], prior['content_hash'], stamp))
        old_key = f"stock-news:{prior['id']}:{prior['content_hash']}:CEDR"
        assert not queue_or_send(cur, prior, old_key, 'stock_news', 'עדכון על לוח הזמנים', at,
                                 title='עדכון על לוח הזמנים', tickers=['CEDR'])
        assert cur.execute('SELECT last_error FROM scanner_news_jobs').fetchone()[0] == (
            'publication_gate_review:material_change_not_established')
        if prior_delivery:
            status, message = prior_delivery, 'synthetic'
            if prior_delivery.startswith('digest_'):
                status, message = 'news_digest_member', 'news-digest:test'
                parent = 'news_digest_pending' if prior_delivery == 'digest_pending' else 'cancelled'
                cur.execute("""INSERT INTO scanner_telegram_outbox(dedupe_key,event_type,message,status,
                    attempts,next_attempt_at,created_at) VALUES(?,'news_digest','{}',?,0,?,?)""",
                    (message, parent, stamp, stamp))
            cur.execute("""INSERT INTO scanner_telegram_outbox(dedupe_key,event_type,message,status,
                attempts,next_attempt_at,created_at) VALUES(?,'stock_news',?,?,0,?,?)""",
                (old_key, message, status, stamp, stamp))

    verdict = Mock(return_value={'duplicate_of': prior['id'], 'material_new_fact': False})
    monkeypatch.setattr(news_quality, 'news_call', verdict)
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError('No real model')))
    duplicate = news_quality._public_duplicate(candidate, news_quality.source_facts(candidate))
    active = prior_delivery in {'sent', 'pending', 'digest_pending'}
    assert duplicate == (prior['id'] if active else 0)
    assert verdict.call_count == int(active)
    if not active:
        with database.get_db_connection() as conn:
            key = f"stock-news:{candidate['id']}:{candidate['content_hash']}:CEDR"
            title = 'סידר צופה עיכוב בהגשת הבקשה בארצות הברית'
            assert queue_or_send(conn.cursor(), candidate, key, 'stock_news', title, at,
                                 title=title, tickers=['CEDR'])
            assert conn.execute('SELECT status FROM scanner_telegram_outbox WHERE dedupe_key=?',
                                (key,)).fetchone()[0] == 'news_digest_member'


def test_yahoo_rating_action_under_price_headline_enters_analyst_digest(pg, monkeypatch):
    import json

    import database
    from news_hourly_digest import queue_or_send

    for key, value in {
        'AI_TRADER_OPERATION_MODE': 'news_only',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
        'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': 'true',
        'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true',
        'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true',
        'TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED': 'true',
        'TELEGRAM_ANALYST_UPDATES_THREAD_ID': '880',
        'TELEGRAM_CHAT_ID': '-1009876',
        'TELEGRAM_MARKET_NEWS_THREAD_ID': '21',
        'NEWS_EVENTS_RUNTIME': 'false',
    }.items():
        monkeypatch.setenv(key, value)
    at = datetime(2026, 12, 5, 10, 20, tzinfo=timezone.utc)
    stamp = at.isoformat().replace('+00:00', 'Z')
    title = 'מניית סידר עלתה אחרי שנורתבנק שדרגה את דירוגה'
    with database.get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE ne_control SET mode='phase1',not_before='' WHERE id=1")
        cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,provider,
            published_at,fetched_at,content_hash,analysis_status)
            VALUES('rating','market','Cedar Shares Rise After Northbank Upgrade','Sample',
                   'https://example.test/rating','yahoo_priority',?,?,'v1','public_translated')""", (stamp, stamp))
        source = dict(cur.execute('SELECT * FROM scanner_news').fetchone())
        key = f"market-news:{source['id']}:v1"
        assert queue_or_send(cur, source, key, 'market_news', title, at, title=title)
        payload = cur.execute("SELECT message FROM scanner_telegram_outbox WHERE event_type='news_digest'").fetchone()['message']
        assert json.loads(payload)['destination'] == 'analyst_update'
