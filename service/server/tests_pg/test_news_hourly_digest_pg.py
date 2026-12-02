from datetime import datetime, timedelta, timezone

from database import get_db_connection
from news_hourly_digest import EVENT, PENDING, SENDING, YAHOO_ONLY_FLAG, closed_hour, delivery_message, divert_claimed_yahoo
from news_pipeline import _z, analyze_news_jobs, ingest_items
from news_quality import PUBLIC_EDITORIAL_VERSION
from scanner_engine import _claim_telegram_outbox


def test_hourly_outbox_claim_and_lease_recovery_on_postgres(pg, monkeypatch):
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
    assert standalone['event_type'] == 'market_news'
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
