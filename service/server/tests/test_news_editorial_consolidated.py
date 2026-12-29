"""Regression fixtures for observed secondary recaps and offline monitoring."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from news_publication_gate import decide
from news_public_noise import public_noise_reason
from news_copy_evidence import copy_feedback
from news_pipeline import _notification_subject
from test_news_editorial_resilience import news, feed
from test_sec_intelligence import isolated

NOW = datetime(2026, 12, 26, 16, tzinfo=timezone.utc)
DELL = "Michael Dell Wins CEO of the Year. The Last Winner’s Stock Fell 47%"
DELL_BODY = "Revenue has more than doubled over the past four years. We analyzed the stock performance of previous winners."
MRNA = "Moderna (MRNA) Cut Propionic Acidemia Crises 54% In A Pivotal Study"
MRNA_BODY = "Moderna and Recordati reported positive pivotal study results for their investigational therapy on December 24, 2026."
COST = "Costco and Nordstrom supplier files for Chapter 11 bankruptcy"
COST_BODY = "Jewelry supplier Savvy Cie filed for Chapter 11 bankruptcy on Dec. 8, 2026."
NAMED = "Savvy Cie, a supplier to Costco and Nordstrom, files for Chapter 11 bankruptcy"
NAMED_FRESH = "Savvy Cie, a supplier to Costco and Nordstrom, files for Chapter 11 bankruptcy"


def row(title, excerpt='', **extra):
    return dict(title=title, provider='yahoo_priority', published_at=NOW.isoformat(),
                source_facts_json=json.dumps({'source_excerpt': excerpt}), **extra)


@pytest.mark.parametrize('title,excerpt', [
    (DELL, ''), (DELL, DELL_BODY), (MRNA, ''), (MRNA, MRNA_BODY),
    (COST, ''), (COST, COST_BODY), (NAMED, COST_BODY),
    (MRNA, 'The article reports that Moderna announced the results today.'),
    ('Acme filed for Chapter 11 bankruptcy on Dec. 8, 2026', ''),
    ('Acme files for Chapter 11 bankruptcy',
     'Acme filed voluntary petitions Dec. 8, 2026 in federal court.'),
])
def test_undated_or_recycled_events_held(title, excerpt):
    story = row(title, excerpt)
    for topic in ('market_news', 'stock_news', 'watchlist_news'):
        assert decide(story, topic).disposition == 'hold'
    assert public_noise_reason(story)


@pytest.mark.parametrize('title,excerpt', [
    ('Acme files for Chapter 11 bankruptcy',
     'Acme filed for Chapter 11 bankruptcy on December 26, 2026.'),
    ('Acme files for Chapter 11 bankruptcy',
     'Acme filed for Chapter 11 bankruptcy on December 25, 2026.'),
    ('Acme files for Chapter 11 bankruptcy',
     'Beta filed for Chapter 11 bankruptcy on December 8, 2026.'),
    ('Acme filed for Chapter 11 bankruptcy on December 26, 2026', ''),
    ('Moderna announces positive Phase 3 trial results for its new drug',
     'The Phase 3 trial began in December 2024. Moderna announced the results today.'),
    ('Michael Dell wins CEO of the year and Dell raises revenue guidance to $10 billion', ''),
    ('Costco supplier files for Chapter 11 bankruptcy; Costco cuts quarterly guidance', ''),
])
def test_fresh_or_distinct_material_events_not_filtered(title, excerpt):
    assert public_noise_reason(row(title, excerpt)) is None


def test_supplier_is_not_customer_subject_and_bad_copy_rejected():
    assert not _notification_subject(row(COST), 'COST', 'Costco', watchlist=True, allow_question=True)
    assert not _notification_subject(row(NAMED_FRESH), 'COST', 'Costco', watchlist=True, allow_question=True)
    assert _notification_subject(row(NAMED_FRESH), 'SAVV', 'Savvy Cie', watchlist=True, allow_question=True)
    assert _notification_subject(row('Costco files for Chapter 11 bankruptcy'), 'COST', 'Costco')
    assert copy_feedback(COST, COST_BODY, 'ספקני Costco ו-Nordstrom מגישים בקשה לפשיטת רגל תחת סעיף 11')
    assert not copy_feedback(COST, COST_BODY, 'ספקית של Costco ו-Nordstrom הגישה בקשה להגנה מפני נושים לפי פרק 11')


def test_recaps_never_enter_public_outbox(isolated, news):
    from news_hourly_digest import queue_or_send

    examples = ((DELL, DELL_BODY, 'מייקל דל זכה בתואר מנכ״ל השנה. מניית הזוכה הקודם ירדה ב־47%'),
                (MRNA, '', 'Moderna הפחיתה את המשברים המטבוליים ב־54% במחקר מכריע'),
                (COST, COST_BODY, 'ספקית של Costco ו־Nordstrom הגישה בקשה להגנה מפני נושים לפי פרק 11'))
    with isolated() as conn:
        cur = conn.cursor()
        for i, (title, excerpt, shown) in enumerate(examples):
            source = row(title, excerpt)
            cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,
                provider,content_hash,analysis_status,source_facts_json)
                VALUES(?,'market',?,'Synthetic',?,?,?,?,?,'public_translated',?)""",
                (str(i), title, f'https://example.test/old-{i}', NOW.isoformat(), NOW.isoformat(),
                 source['provider'], f'{i:020d}', source['source_facts_json']))
            item = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?',(cur.lastrowid,)).fetchone())
            assert not queue_or_send(cur,item,f"market-news:{item['id']}:{item['content_hash']}",
                                     'market_news',shown,NOW+timedelta(minutes=1),title=shown)
        assert not conn.execute("SELECT 1 FROM scanner_telegram_outbox WHERE event_type IN ('news_digest','market_news','stock_news')").fetchone()


def test_verified_issuer_release_remains_eligible():
    from news_events.yahoo_press_release import SOURCE_KIND
    story = row(MRNA, source_kind=SOURCE_KIND, publisher='GlobeNewswire',
                url='https://finance.yahoo.com/news/issuer-release.html')
    assert public_noise_reason(story) is None
    assert decide(story,'stock_news').disposition in {'direct','digest'}
    assert public_noise_reason(dict(story,publisher='Unverified Opinion'))
    assert public_noise_reason(dict(story,url='https://example.org/other'))


def test_sec_disk_cache_does_not_extend_membership_age(isolated, news, monkeypatch, tmp_path):
    import stock_scanner
    import sec_intelligence as sec
    d0 = NOW - timedelta(days=6)
    members = {f'T{i:02d}': dict(symbol=f'T{i:02d}', company=f'Test {i}', indexes=(
        ['S&P 500', 'Nasdaq-100'] if i < 100 else ['S&P 500'])) for i in range(500)}
    cik = '0000000001'
    path = tmp_path / 'universe.json'
    path.write_text(json.dumps(dict(fetched_at=d0.timestamp(), members=members,
                                    sources=[stock_scanner.SP500_URL, stock_scanner.NASDAQ100_URL])))
    monkeypatch.setattr(stock_scanner, 'UNIVERSE_FILE', path)
    monkeypatch.setattr(stock_scanner, 'settings', lambda: {'universe_cache_ttl': 86400, 'universe': ['sp500', 'nasdaq100']})
    monkeypatch.setattr(stock_scanner, '_fetch_universe', Mock(side_effect=RuntimeError('index offline')))
    monkeypatch.setattr(stock_scanner.time, 'time', lambda: d0.timestamp())
    monkeypatch.setattr(sec, '_user_agent', lambda: 'Synthetic')
    monkeypatch.setattr(sec, 'fetch', Mock(return_value=(None, {})))
    mapping = {cik: ['T00']}
    d0_result = sec.discover_cycle(d0, mapping=mapping)
    sid = d0_result['universe_snapshot_id']

    # A normal cache hit within TTL keeps the original observation too.
    d0_later = d0 + timedelta(hours=12)
    monkeypatch.setattr(stock_scanner.time, 'time', lambda: d0_later.timestamp())
    assert sec.discover_cycle(d0_later, mapping=mapping)['universe_snapshot_id'] == sid
    with isolated() as conn:
        assert conn.execute('SELECT observed_at FROM si_universe_snapshots').fetchone()['observed_at'] == sec._z(d0)

    monkeypatch.setattr(stock_scanner.time, 'time', lambda: NOW.timestamp())
    d6_result = sec.discover_cycle(NOW, mapping=mapping)
    assert d6_result['status'] == 'degraded'
    assert d6_result['universe_source'] == 'revalidated_prior'
    assert d6_result['universe_snapshot_id'] == sid
    with isolated() as conn:
        assert conn.execute('SELECT count(*) n FROM si_universe_snapshots').fetchone()['n'] == 1
        assert conn.execute('SELECT observed_at FROM si_universe_snapshots').fetchone()['observed_at'] == sec._z(d0)
    d8 = NOW + timedelta(days=2)
    monkeypatch.setattr(stock_scanner.time, 'time', lambda: d8.timestamp())
    with pytest.raises(RuntimeError, match='index offline'):
        sec.discover_cycle(d8, mapping=mapping)
    # A future timestamp in the disk cache must not substitute for a fresh index.
    path.write_text(json.dumps(dict(fetched_at=(d8 + timedelta(days=2)).timestamp(), members=members)))
    with pytest.raises(RuntimeError, match='index offline'):
        stock_scanner.load_universe()


def test_openrouter_observed_readiness_only(isolated, news, monkeypatch):
    import news_delivery_watch as watch
    import database
    monkeypatch.setenv('AI_TRADER_CLOUD', 'true')
    monkeypatch.setenv('AI_TRADER_ROLE', 'telegram')
    monkeypatch.setenv('OPENROUTER_NEWS_MODEL', 'fixture/provider-model')
    monkeypatch.setenv('AI_OPENROUTER_FALLBACK_ENABLED', 'true')
    with isolated() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS ai_call_usage
            (call_id TEXT PRIMARY KEY, task TEXT, parent_task TEXT, model TEXT, timestamp TEXT, success INTEGER, generation_id TEXT)''')
        conn.execute('''INSERT INTO ai_call_usage(call_id,task,parent_task,model,timestamp,success,generation_id)
            VALUES (?,?,?,?,?,?,?)''',
            ('good','news_translation','news_translation','fixture/provider-model',
             (NOW-timedelta(minutes=1)).isoformat(),1,'gen-example'))
        assert watch._metrics(conn, NOW)['ready']
        monkeypatch.setenv('AI_OPENROUTER_FALLBACK_ENABLED', 'false')
        assert not watch._metrics(conn, NOW)['ready']
        monkeypatch.setenv('AI_OPENROUTER_FALLBACK_ENABLED', 'true')
        assert not watch._metrics(conn, NOW + timedelta(minutes=30))['ready']
        conn.execute('''INSERT INTO ai_call_usage(call_id,task,parent_task,model,timestamp,success,generation_id)
            VALUES (?,?,?,?,?,?,?)''',
            ('bad','news_translation','news_translation','fixture/provider-model',
             NOW.isoformat(),0,None))
        assert not watch._metrics(conn, NOW + timedelta(seconds=1))['ready']



def test_sec_cold_start_grace_and_persistent_alert(isolated, news, monkeypatch):
    import news_delivery_watch as watch
    monkeypatch.setenv('AI_TRADER_CLOUD', 'true')
    monkeypatch.setenv('AI_TRADER_ROLE', 'telegram')
    monkeypatch.setenv('SEC_INTELLIGENCE_MODE', 'paper')
    with isolated() as conn:
        conn.execute('CREATE TABLE admin_alerts(dedupe_key TEXT PRIMARY KEY,message TEXT,created_at TEXT)')
    for i in range(10):
        result = watch.check(NOW+timedelta(minutes=10*i))
        with isolated() as conn:
            count = conn.execute("SELECT count(*) n FROM admin_alerts WHERE dedupe_key LIKE 'news-quality:%'").fetchone()['n']
        assert count == int(i >= 8)
        if i < 6:
            assert 'sec' not in result['streaks']
    monkeypatch.setenv('SEC_INTELLIGENCE_MODE','off')
    result = watch.check(NOW+timedelta(minutes=100))
    assert result['sec_empty_since'] is None


def test_authorized_fallback_silence_creates_one_private_alert(isolated, news, monkeypatch):
    import news_delivery_watch as watch
    monkeypatch.setenv('AI_TRADER_CLOUD', 'true')
    monkeypatch.setenv('AI_TRADER_ROLE', 'telegram')
    monkeypatch.setenv('SEC_INTELLIGENCE_MODE', 'off')
    monkeypatch.setenv('OPENROUTER_NEWS_MODEL', 'fixture/provider-model')
    monkeypatch.setenv('AI_OPENROUTER_FALLBACK_ENABLED', 'true')
    monkeypatch.setattr('scanner_engine.market_session_state', lambda _: {'is_open': True})
    with isolated() as conn:
        conn.execute('CREATE TABLE admin_alerts(dedupe_key TEXT PRIMARY KEY,message TEXT,created_at TEXT)')
        conn.execute("""CREATE TABLE IF NOT EXISTS ai_call_usage
            (call_id TEXT PRIMARY KEY, task TEXT, parent_task TEXT, model TEXT, timestamp TEXT, success INTEGER, generation_id TEXT)""")
        for i in range(100):
            conn.execute("""INSERT INTO scanner_news
                (fingerprint, scope, title, publisher, url, published_at, fetched_at, analysis_status)
                VALUES(?,'market','Fixture','Synthetic','https://example.test/',?,?,'rejected')""",
                (str(i), (NOW-timedelta(minutes=30)).isoformat(), (NOW-timedelta(minutes=30)).isoformat()))
    for i in range(4):
        current = NOW+timedelta(minutes=i*10)
        with isolated() as conn:
            conn.execute("""INSERT INTO ai_call_usage(call_id,task,parent_task,model,timestamp,success,generation_id)
                VALUES (?,?,?,?,?,?,?)""", (str(i),'news_translation','news_translation','fixture/provider-model',
                (current-timedelta(seconds=2)).isoformat(),1,'gen-example-'+str(i)))
        result=watch.check(current)
        assert result['metrics']['ready']
        with isolated() as conn:
            count=conn.execute("SELECT count(*) n FROM admin_alerts WHERE dedupe_key LIKE 'news-quality:%'").fetchone()['n']
            assert count==int(i>=2)
            assert not conn.execute('SELECT 1 FROM scanner_telegram_outbox').fetchone()
