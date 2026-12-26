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


def test_observed_fallback_and_uninitialized_sec_use_private_alerts(pg, monkeypatch):
    """Exercise the real usage ledger and persisted grace, without any AI/HTTP."""
    import scanner_engine
    from news_publication_gate import FLAG

    now = datetime(2026,12,23,16,tzinfo=timezone.utc)
    for key, value in {
        FLAG: 'true', 'AI_TRADER_OPERATION_MODE':'news_only', 'AI_INFERENCE_MODE':'ollama_first',
        'AI_OPENROUTER_FALLBACK_ENABLED':'true','OPENROUTER_NEWS_MODEL':'fixture/provider-model',
        'NEWS_EVENTS_RUNTIME':'false', 'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
        'SEC_INTELLIGENCE_MODE':'paper', 'AI_TRADER_ROLE':'telegram', 'AI_TRADER_CLOUD':'true',
    }.items():
        monkeypatch.setenv(key,value)
    monkeypatch.setattr(scanner_engine,'market_session_state',lambda _: {'is_open':True})
    seen = (now-timedelta(minutes=30)).isoformat()
    with database.get_db_connection() as conn:
        for i in range(100):
            conn.execute("""INSERT INTO scanner_news
                (fingerprint,scope,title,publisher,url,published_at,fetched_at,analysis_status)
                VALUES(?,'market','Fixture','Synthetic','https://example.test/',?,?,'rejected')""",
                (f'fixture-{i}',seen,seen))
    for step in range(10):
        current=now+timedelta(minutes=10*step)
        with database.get_db_connection() as conn:
            conn.execute("""INSERT INTO ai_call_usage
                (call_id,task,parent_task,model,latency,timestamp,success,generation_id)
                VALUES(?,?,?,?,?,?,?,?)""",
                (str(step),'news_translation','news_translation','fixture/provider-model',0.0,
                 (current-timedelta(seconds=2)).isoformat(),1,f'gen-fixture-{step}'))
        state=news_delivery_watch.check(current)
        assert state['metrics']['ready']
        with database.get_db_connection() as conn:
            count=conn.execute("SELECT count(*) n FROM admin_alerts WHERE dedupe_key LIKE 'news-quality:%'").fetchone()['n']
            assert count==int(step>=2)+int(step>=8)
            assert not conn.execute('SELECT 1 FROM scanner_telegram_outbox').fetchone()
    monkeypatch.setenv('AI_OPENROUTER_FALLBACK_ENABLED','false')
    with database.get_db_connection() as conn:
        assert not news_delivery_watch._metrics(conn,current)['ready']


def test_general_outage_with_translation_model_and_specialist_receipts(pg,monkeypatch):
    import scanner_engine
    from news_publication_gate import FLAG
    now=datetime(2026,12,23,16,tzinfo=timezone.utc)
    for key,value in {
        FLAG:'true','AI_TRADER_OPERATION_MODE':'news_only','AI_INFERENCE_MODE':'ollama_first',
        'AI_OPENROUTER_FALLBACK_ENABLED':'true','OPENROUTER_NEWS_MODEL':'fixture/analysis',
        'OPENROUTER_TRANSLATION_MODEL':'fixture/translation','NEWS_EVENTS_RUNTIME':'false',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false','SEC_INTELLIGENCE_MODE':'off',
        'AI_TRADER_ROLE':'telegram','AI_TRADER_CLOUD':'true','TELEGRAM_MARKET_NEWS_THREAD_ID':'21',
        'TELEGRAM_MACRO_NEWS_THREAD_ID':'22','TELEGRAM_ANALYST_UPDATES_THREAD_ID':'23',
    }.items():
        monkeypatch.setenv(key,value)
    monkeypatch.setattr(scanner_engine,'market_session_state',lambda _: {'is_open':True})
    stamp=(now-timedelta(minutes=40)).isoformat()
    with database.get_db_connection() as conn:
        # The actual general lane, not macro releases or analyst records.
        for i in range(10):
            title=f'Bank of Fixture {i} hit by a cyberattack, temporarily suspends mobile banking.'
            conn.execute("""INSERT INTO scanner_news
                (fingerprint,scope,title,publisher,url,published_at,fetched_at,analysis_status,provider)
                VALUES(?,'market',?,'Fixture','https://example.test/',?,?,'pending_analysis','telegram_channels')""",
                (str(i),title,stamp,stamp))
        conn.execute("""INSERT INTO scanner_telegram_outbox
            (dedupe_key,event_type,message,status,next_attempt_at,created_at,sent_at)
            VALUES('fixture-analyst','analyst_update','Fixture','sent',?,?,?)""",(stamp,stamp,stamp))
    for step in range(3):
        current=now+timedelta(minutes=10*step)
        with database.get_db_connection() as conn:
            conn.execute("""INSERT INTO ai_call_usage
                (call_id,task,parent_task,model,latency,timestamp,success,generation_id)
                VALUES(?,?,?,?,?,?,?,?)""",
                (str(step),'news_translation','news_translation','fixture/translation',0.0,
                 (current-timedelta(seconds=2)).isoformat(),1,f'gen-{step}'))
        result=news_delivery_watch.check(current)
        assert result['metrics']['ready'] and result['metrics']['general_candidates']==10
        assert result['metrics']['general_sent']==0 and result['streaks']['general_silent']==step+1
    with database.get_db_connection() as conn:
        assert conn.execute("SELECT count(*) n FROM admin_alerts WHERE dedupe_key LIKE 'news-quality:%'").fetchone()['n']==1
        assert conn.execute('SELECT count(*) n FROM scanner_telegram_outbox').fetchone()['n']==1


def test_legacy_sec_discovery_snapshot_does_not_gain_valid_provenance(pg):
    import json
    import sec_intelligence as sec
    now=datetime(2026,12,26,16,tzinfo=timezone.utc)
    observed=now-timedelta(days=2)
    member={'ABC':dict(company='Acme',indexes=['S&P 500'],mapping='verified',issuer_cik='0000000001')}
    with database.get_db_connection() as conn:
        conn.execute('INSERT INTO si_universe_snapshots VALUES(?,?,?,?)',
            (sec._hash(observed.date().isoformat(),member),sec._z(observed),json.dumps(['sp500']),json.dumps(member)))
    assert sec._prior_issuers(now)==(None,{})
    sid,_=sec.save_universe({'ABC':dict(company='Acme',indexes=['S&P 500'])},{'0000000001':['ABC']},observed)
    assert sec._prior_issuers(now)==(sid,{'ABC':'0000000001'})
    assert sec._prior_issuers(observed+timedelta(days=7,seconds=1))==(None,{})
