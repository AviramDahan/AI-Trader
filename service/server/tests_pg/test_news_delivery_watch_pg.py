"""Fixture-only PG checks in the normal disposable schema."""
from datetime import datetime, timedelta, timezone

import database
import news_delivery_watch
import news_pipeline


def test_backoff_and_private_warning(pg, monkeypatch):
    from news_publication_gate import FLAG
    now = datetime(2026, 12, 23, 16, tzinfo=timezone.utc)
    for key, value in {
        FLAG: 'true', 'AI_TRADER_OPERATION_MODE':'news_only', 'AI_INFERENCE_MODE':'ollama_first',
        'AI_OPENROUTER_FALLBACK_ENABLED':'false', 'NEWS_EVENTS_RUNTIME':'false',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
        'SEC_INTELLIGENCE_MODE':'paper', 'AI_TRADER_ROLE':'telegram', 'AI_TRADER_CLOUD':'true',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr('news_local_backoff.remaining', lambda: 300)
    monkeypatch.setattr(news_pipeline, '_public_queue_after_job', 0)
    news_pipeline.ingest_items([dict(title=title, publisher='Fixture', provider='yahoo_priority',
        tickers=['NOVA'], url=f'https://example.test/fixtures/{i}', published_at=now.isoformat())
        for i, title in enumerate(('Nova wins company of the year', 'Nova signs supply contract with Vector'))], now)
    news_pipeline.maintain_offline_queue(now)
    with database.get_db_connection() as conn:
        jobs = conn.execute('SELECT status,attempts FROM scanner_news_jobs ORDER BY id').fetchall()
        assert sorted((r['status'],r['attempts']) for r in jobs)==[('done',0),('pending',0)]
        conn.execute('INSERT INTO si_checkpoints(issuer_cik,last_checked_at) VALUES(?,?)',
                     ('0000000001',news_pipeline._z(now-timedelta(days=2))))
    for step in (0,10,20,30):
        news_delivery_watch.check(now+timedelta(minutes=step))
    with database.get_db_connection() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM admin_alerts WHERE dedupe_key LIKE 'news-quality:%'").fetchone()['n']==1
        assert not conn.execute('SELECT * FROM scanner_telegram_outbox').fetchall()
