from datetime import datetime, timedelta, timezone

import pytest

from database import get_db_connection
from news_hourly_digest import EVENT, PENDING, SENDING, YAHOO_ONLY_FLAG, closed_hour, delivery_message, divert_claimed_yahoo
from news_pipeline import _z, analyze_news_jobs, ingest_items
from news_quality import PUBLIC_EDITORIAL_VERSION
from scanner_engine import _claim_telegram_outbox


def test_public_report_waits_in_postgres_and_resumes_with_verified_facts(pg, monkeypatch):
    from news_public_facts import FLAG, MISSING

    for key, value in {'AI_TRADER_OPERATION_MODE': 'news_only', FLAG: 'true',
                       'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
                       'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
                       'NEWS_EVENTS_RUNTIME': 'false'}.items():
        monkeypatch.setenv(key, value)
    at = datetime.now(timezone.utc)
    article = dict(title='Agency publishes a progress report', publisher='Synthetic publisher',
                   url='https://example.test/posted-report', provider='telegram_channels',
                   published_at=_z(at), source_excerpt='', tickers=[])
    ingest_items([article], at)

    def should_not_analyze(rows):
        raise AssertionError('missing evidence must wait before analysis')

    assert analyze_news_jobs(analyzer=should_not_analyze, at=at)['errors'] == []
    with get_db_connection() as conn:
        job, = conn.execute('SELECT status,attempts,last_error FROM scanner_news_jobs').fetchall()
        assert dict(job) == dict(status='retry', attempts=0, last_error=MISSING)
    next_poll = at + timedelta(minutes=2)
    ingest_items([{**article, 'provider': 'federal_reserve',
                   'source_excerpt': 'The agency completed an independent inspection of the facility.'}], next_poll)
    result = analyze_news_jobs(analyzer=lambda rows: [
        dict(id=r['id'], related=True, quality_version=PUBLIC_EDITORIAL_VERSION, _public_translation_only=True,
             title_he='הרשות פרסמה דוח התקדמות', summary_he='הרשות השלימה בדיקה עצמאית של המתקן',
             interpretation_he='') for r in rows], at=next_poll)
    assert result['alerts'] == 1
    with get_db_connection() as conn:
        notice, = conn.execute("SELECT message FROM scanner_telegram_outbox WHERE event_type='market_news'").fetchall()
        assert 'השלימה בדיקה' in notice['message']


def test_hourly_outbox_claim_and_lease_recovery_on_postgres(pg, monkeypatch):
    monkeypatch.setenv('TELEGRAM_NEWS_SINGLE_POSTS_ENABLED', 'false')
    env = {'AI_TRADER_OPERATION_MODE': 'news_only',
           'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
           'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
           'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', 'NEWS_EVENTS_RUNTIME': 'false',
           'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '321'}
    for key, value in env.items():
        monkeypatch.setenv(key,value)
    now = datetime.now(timezone.utc).replace(minute=15, second=0, microsecond=0)
    monkeypatch.setattr('scanner_engine.now_z', lambda:_z(now))
    for index,title in enumerate(('Synthetic cuts guidance after a supplier delay',
                                  'Market commentary on the Example issuer')):
        monkeypatch.setenv(YAHOO_ONLY_FLAG, 'true' if index else 'false')
        article = {'title':title,'source_excerpt':'','provider':'yahoo_priority',
                   'publisher':'Zacks','url':f'https://example.test/news/{index}',
                   'published_at':_z(now),'source_kind':'headline_metadata','tickers':['SYN']}
        assert ingest_items([article], now)['inserted'] == 1
        analysis = analyze_news_jobs(analyzer=lambda rows: [
            dict(id=r['id'],related=True,quality_version=PUBLIC_EDITORIAL_VERSION,
                 title_he=f'סקירת השקעות לחברה מעודכנת {index}',summary_he='',interpretation_he='') for r in rows],
            at=now)
        assert analysis['alerts'] == 1
    standalone, = _claim_telegram_outbox()
    assert standalone['event_type'] == 'stock_news'
    assert divert_claimed_yahoo(standalone, now)
    assert _claim_telegram_outbox() == []
    close = closed_hour(now)
    with get_db_connection() as conn:
        row, = conn.execute('SELECT * FROM scanner_telegram_outbox WHERE event_type=?',(EVENT,)).fetchall()
        assert row['status'] == PENDING
        assert delivery_message(conn,row,close-timedelta(seconds=1)) is None

    monkeypatch.setattr('scanner_engine.now_z', lambda:_z(close))
    claimed, = _claim_telegram_outbox()
    assert claimed['status'] == SENDING
    assert _claim_telegram_outbox() == []
    with get_db_connection() as conn:
        topic,text = delivery_message(conn,claimed,close)
        assert topic == 'market_news'
        assert text.count('סקירת השקעות') == 2

    monkeypatch.setattr('scanner_engine.now_z', lambda:_z(close+timedelta(minutes=6)))
    assert _claim_telegram_outbox() == []
    with get_db_connection() as conn:
        after, = conn.execute('SELECT status,last_error FROM scanner_telegram_outbox WHERE event_type=?',(EVENT,)).fetchall()
        assert after['status']=='failed'
        assert after['last_error']=='news_digest_delivery_unknown_manual_review'


@pytest.mark.parametrize('gate_on', ('false', 'true'))
def test_confirmed_hourly_digest_receipts_are_reused_on_postgres(pg, monkeypatch, gate_on):
    import json

    from news_hourly_digest import deliver, queue_or_send
    from news_publication_gate import FLAG

    for key, value in {'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
                       'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
                       'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
                       'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', YAHOO_ONLY_FLAG: 'true', FLAG: gate_on,
                       'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '321'}.items():
        monkeypatch.setenv(key, value)
    at = datetime.now(timezone.utc).replace(hour=12, minute=15, second=0, microsecond=0)
    title = 'Synthetic cuts its guidance after a supplier delay'
    translated = 'סינתטיק הורידה את התחזית בעקבות עיכוב אצל ספק'
    def queue(source, when, suffix):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,
                provider,content_hash,analysis_status)
                VALUES(?,'market',?,'Synthetic',?,?,?,?,'version-one','public_translated')""",
                (suffix, title, f'https://example.test/{suffix}', _z(at), _z(when), source))
            row = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?',(cur.lastrowid,)).fetchone())
            assert queue_or_send(cur, row, f"market-news:{row['id']}:version-one", 'market_news',
                                 translated, when, title=translated)
            return row['id']

    original = queue('yahoo_priority', at, 'first')
    close = closed_hour(at)
    monkeypatch.setattr('scanner_engine.now_z', lambda: _z(close))
    page, = _claim_telegram_outbox()
    def send(text, _cfg, destination, **kwargs):
        assert translated in text and destination == 'market_news' and kwargs['require_receipt']
        return 'sent'
    assert deliver(page, {'telegram_enabled': True}, close, send) == 'sent'
    queue('scanner_yahoo', close, 'second')
    with get_db_connection() as conn:
        first = conn.execute("SELECT message FROM scanner_telegram_outbox WHERE status='sent'").fetchone()
        assert [part['news_id'] for part in json.loads(first['message'])['published_articles']] == [original]
        pending = conn.execute("SELECT * FROM scanner_telegram_outbox WHERE status=?", (PENDING,)).fetchone()
        assert delivery_message(conn, pending, closed_hour(close)) is None


def test_single_publication_is_due_immediately_and_keeps_legacy_receipts(pg, monkeypatch):
    import json

    from news_hourly_digest import deliver, queue_or_send
    from news_publication_gate import FLAG

    for key, value in {'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
                       'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
                       'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
                       'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', YAHOO_ONLY_FLAG: 'true', FLAG: 'true',
                       'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '321'}.items():
        monkeypatch.setenv(key, value)
    at = datetime.now(timezone.utc).replace(minute=15, second=0, microsecond=0)
    old = 'Cedar cuts its guidance after a supplier delay'
    other = 'Nova secures a $120 million credit facility from Example Bank'
    copy_old = 'חברת סידר הורידה את התחזית בעקבות עיכוב אצל ספק'
    copy_other = 'חברת נובה השיגה מסגרת אשראי של 120 מיליון דולר מבנק דוגמה'

    def enqueue(name, title, translated, now):
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,
                provider,content_hash,analysis_status)
                VALUES(?,'market',?,'Synthetic',?,?,?,'yahoo_priority','version-one','public_translated')""",
                (name, title, f'https://example.test/{name}', _z(at), _z(now)))
            row = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?',(cur.lastrowid,)).fetchone())
            key = f"market-news:{row['id']}:version-one"
            assert queue_or_send(cur, row, key, 'market_news', translated, now, title=translated)
            assert not queue_or_send(cur, row, key, 'market_news', translated, now, title=translated)

    monkeypatch.setenv('TELEGRAM_NEWS_SINGLE_POSTS_ENABLED', 'false')
    enqueue('old-hourly', old, copy_old, at)
    close = closed_hour(at)
    monkeypatch.setattr('scanner_engine.now_z', lambda: _z(close))
    legacy, = _claim_telegram_outbox()
    assert deliver(legacy, {'telegram_enabled': True}, close, lambda *_, **__: 'sent') == 'sent'

    monkeypatch.delenv('TELEGRAM_NEWS_SINGLE_POSTS_ENABLED')
    now = close + timedelta(minutes=3)
    enqueue('old-copy', old, copy_old, now)
    enqueue('different', other, copy_other, now)
    monkeypatch.setattr('scanner_engine.now_z', lambda: _z(now))
    pages = _claim_telegram_outbox()
    assert len(pages) == 2
    assert all(json.loads(row['message'])['single_post'] for row in pages)
    sent = []

    def send(text, _cfg, topic, **kwargs):
        sent.append((text, topic))
        assert kwargs['require_receipt']
        return 'sent'

    assert [deliver(row, {'telegram_enabled': True}, now, send) for row in pages] == ['cancelled','sent']
    assert sent == [('📰 ' + copy_other, 'market_news')]
    assert not _claim_telegram_outbox()


def test_device_receipt_survives_commit_only_and_keeps_new_model(pg, monkeypatch):
    from news_publication_receipts import evidence, duplicate, history, remember

    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100123")
    monkeypatch.setenv("TELEGRAM_MARKET_NEWS_THREAD_ID", "321")
    at = datetime(2026, 12, 21, 16, tzinfo=timezone.utc)
    later = at + timedelta(hours=38)

    def receipt(title, when):
        source = dict(title=title, provider="yahoo_priority", published_at=_z(when))
        return evidence(source, title, "market_news", ["SYN"], 3)

    first = receipt("Synthetic Wins FDA Clearance for Example 850 System", at)
    second = receipt("SYN Gets FDA Clearance for New Example 850 System", later)
    assert first and second
    with get_db_connection() as conn:
        remember(conn, [first], at)
        conn.rollback()
    with get_db_connection() as conn:
        assert not duplicate(second, history(conn, later))
        remember(conn, [first], at)
        conn.commit()
    with get_db_connection() as conn:
        saved = history(conn, later)
        assert duplicate(second, saved)
        assert not duplicate(receipt("SYN Gets FDA Clearance for Example 860 System", later), saved)
