import sqlite3
from datetime import datetime, timezone

from news_observability import build


AT = datetime(2026, 11, 23, 20, tzinfo=timezone.utc)


def projection_fixture():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE scanner_news(id INT PRIMARY KEY, analysis_status TEXT, analysis_error TEXT,
            provider TEXT, title TEXT, source_facts_json TEXT, collected_at TEXT, content_hash TEXT, news_category TEXT);
        CREATE TABLE scanner_news_jobs(news_id INT PRIMARY KEY,last_error TEXT);
        CREATE TABLE scanner_news_sources(provider TEXT, news_id INT, collected_at TEXT);
        CREATE TABLE scanner_news_providers(provider TEXT,status TEXT,last_attempt_at TEXT,last_received_count INT,
            last_ingested_count INT,last_duplicate_count INT,last_rejected_assignment_count INT,last_rejected_date_count INT);
        CREATE TABLE scanner_telegram_outbox(dedupe_key TEXT PRIMARY KEY, event_type TEXT, status TEXT,
            created_at TEXT, sent_at TEXT, last_error TEXT, message TEXT);
        CREATE TABLE scanner_news_watchlist(ticker TEXT, enabled INT);
        CREATE TABLE si_universe_snapshots(id TEXT, members_json TEXT, observed_at TEXT);
        CREATE TABLE si_filing_jobs(accession TEXT PRIMARY KEY, issuer_cik TEXT, accepted_at TEXT, form TEXT, status TEXT);
        CREATE TABLE si_checkpoints(issuer_cik TEXT, last_checked_at TEXT);
        INSERT INTO scanner_news(id,analysis_status,analysis_error) VALUES
            (7,'analyzed',NULL),(8,'analysis_error','private-error-body');
        INSERT INTO scanner_news_providers VALUES ('quiet','ok','2026-11-23T15:00:00Z',2,0,1,1,0);
        INSERT INTO scanner_news_sources VALUES
            ('sec',7,'2026-11-23T14:00:00Z'),('sec',7,'2026-11-23T14:00:01+00:00'),
            ('sec',8,'2026-11-23T15:00:00Z'),('wire',7,'2026-11-23T16:00:00Z'),
            ('wire',8,'2026-11-23T20:00:00Z');
        INSERT INTO scanner_telegram_outbox VALUES
            ('market-news:7:v1','market_news','sent','2026-11-23T13:59:00Z','2026-11-23T16:00:00Z',NULL,NULL),
            ('stock-news:7:v1:SYN','stock_news','sent','2026-11-23T15:00:00Z','2026-11-23T17:00:00Z',NULL,NULL),
            ('market-news:8:v1','market_news','cancelled','2026-11-23T17:00:00Z',NULL,'company_report_requires_structured_filing',NULL),
            ('sec-intelligence:one','sec_intelligence','sent','2026-11-22T13:00:00Z','2026-11-22T13:05:00Z',NULL,NULL);
        INSERT INTO scanner_news_watchlist VALUES ('SYN',1),('SYN.B',1),('UNKNOWN',1),('OFF',0);
        INSERT INTO si_universe_snapshots VALUES ('prior','{
           "SYN":{"mapping":"verified","issuer_cik":"0000000001"},
           "SYN.B":{"mapping":"verified","issuer_cik":"0000000001"},
           "UNKNOWN":{"mapping":"unknown_or_ambiguous","issuer_cik":"0000000002"}}','2026-11-23T12:00:00Z'),
            ('future','{}','2026-11-23T21:00:00Z');
        INSERT INTO si_filing_jobs VALUES
            ('one','0000000001','2026-11-22T13:00:00Z','10-Q','processed'),
            ('two','0000000001','2026-11-22T14:00:00Z','10-Q/A','processed'),
            ('three','0000000001','2026-11-22T15:00:00Z','8-K','processed'),
            ('four','0000000002','2026-11-22T16:00:00Z','10-K','processed');
        INSERT INTO si_checkpoints VALUES ('0000000001','2026-11-23T13:00:00Z');
        PRAGMA query_only=ON;
    """)
    return conn


def test_attribution_separates_receipts_acks_and_exact_sec_filings(monkeypatch):
    monkeypatch.delenv('NEWS_EVENTS_RUNTIME', raising=False)
    with projection_fixture() as conn:
        data = build(conn, AT)
    sec, wire, quiet = data['sources']['rows']
    assert (sec['receipts'], sec['items'], sec['linked_acknowledged']) == (3, 2, 1)
    assert sec['stages'] == {'analyzed': 1, 'error': 1}
    assert sec['reasons'] == {'other': 1}
    assert (wire['receipts'], wire['linked_acknowledged']) == (1, 1)
    assert quiet['receipts'] == 0 and quiet['latest_check']['counts']['rejected_assignment'] == 1
    assert 'private-error-body' not in str(data)
    market = data['delivery']['rows'][0]
    assert market['counts'] == {'queued_in_window': 1, 'acknowledged': 1, 'cancelled': 1}
    assert market['reasons'] == {'company_report_requires_structured_filing': 1}
    syn, second_class, unknown = data['earnings']['rows']
    assert syn['counts'] == second_class['counts'] == {
        'discovered': 2, 'processed': 2, 'acknowledged': 1, 'processed_without_notice': 1,
    }
    assert syn['discovery_checked_at'] == '2026-11-23T13:00:00Z'
    assert unknown['counts'] is None


def test_canonical_version_links_by_durable_route(monkeypatch):
    monkeypatch.setenv('NEWS_EVENTS_RUNTIME', 'true')
    with projection_fixture() as conn:
        conn.executescript("""
            PRAGMA query_only=OFF;
            CREATE TABLE ne_control (id INT, mode TEXT);
            CREATE TABLE ne_sources (provider_id TEXT,event_id TEXT,collected_at TEXT,active INT);
            CREATE TABLE ne_events (event_id TEXT,status TEXT,reason TEXT);
            CREATE TABLE ne_outbox (dedupe_key TEXT,event_id TEXT,topic TEXT);
            INSERT INTO ne_control VALUES (1,'canonical');
            INSERT INTO ne_events VALUES ('e1','analyzed',NULL),('e2','blocked','identity_unverified');
            INSERT INTO ne_sources VALUES ('wire','e1','2026-11-23T15:00:00Z',1),
                ('wire','e2','2026-11-23T15:00:00Z',1),('withdrawn','e1','2026-11-23T15:00:00Z',0);
            INSERT INTO ne_outbox VALUES ('stock-news:7:v1:SYN','e1','important_stock_news');
            PRAGMA query_only=ON;
        """)
        data = build(conn, AT)
    wire, withdrawn = data['sources']['rows']
    assert wire['items'] == 2 and wire['linked_acknowledged'] == 1
    assert wire['reasons'] == {'identity_unverified': 1}
    assert data['source_yield'] is None
    assert withdrawn['receipts'] == 1 and withdrawn['linked_acknowledged'] == 0
    assert data['delivery']['rows'][0]['route'] == 'important_stock_news'
    assert data['delivery']['rows'][0]['basis'] == 'canonical_route'


def test_capped_cohorts_are_marked_partial(monkeypatch):
    monkeypatch.setattr('news_observability.NEWS_LIMIT', 1)
    monkeypatch.setattr('news_observability.WATCH_LIMIT', 1)
    monkeypatch.delenv('NEWS_EVENTS_RUNTIME', raising=False)
    with projection_fixture() as conn:
        data = build(conn, AT)
    assert all(data[key]['partial'] for key in ('sources', 'delivery', 'earnings'))


def test_report_holds_are_attributed_once_and_observed_at_the_correct_stage(monkeypatch):
    from news_public_facts import MISSING, OMITTED, UNGROUNDED

    monkeypatch.delenv('NEWS_EVENTS_RUNTIME', raising=False)
    with projection_fixture() as conn:
        conn.execute('PRAGMA query_only=OFF')
        for item, error, facts in ((10, MISSING, None),
                                   (11, MISSING, '{"source_excerpt":"The assessment contains multiple chapters."}'),
                                   (12, OMITTED, None), (13, UNGROUNDED, None),
                                   (14, "private arbitrary reason", None)):
            conn.execute("""INSERT INTO scanner_news(id,analysis_status,analysis_error,provider,title,source_facts_json)
                VALUES (?,'analysis_error',NULL,'agency',?,?)""",
                         (item, 'Agency publishes annual report on bank risks', facts))
            conn.execute('INSERT INTO scanner_news_jobs VALUES (?,?)', (item, error))
            conn.executemany('INSERT INTO scanner_news_sources VALUES (?,?,?)',
                             [(source, item, '2026-11-23T16:00:00Z') for source in ('first_relay', 'second_relay')])
        conn.execute('PRAGMA query_only=ON')
        data = build(conn, AT)
    assert data['report_holds'] == dict(partial=False, rows=[dict(provider='agency', reasons={
        'report_source_empty': 1, 'report_finding_unrecognized': 1, OMITTED: 1, UNGROUNDED: 1,
    })])
    assert 'assessment contains' not in str(data)
    assert 'private arbitrary reason' not in str(data)


def test_first_source_counts_only_confirmed_digest_members_and_exact_versions(monkeypatch):
    import json

    monkeypatch.delenv('NEWS_EVENTS_RUNTIME', raising=False)
    stamp = '2026-11-23T15:00:00Z'
    with projection_fixture() as conn:
        conn.execute('PRAGMA query_only=OFF')
        conn.execute("UPDATE scanner_news SET provider='sec',collected_at=?,news_category='macro' WHERE id=7", (stamp,))
        conn.execute("UPDATE scanner_news SET provider='wire',collected_at=?,news_category='company' WHERE id=8", (stamp,))
        conn.executemany("""INSERT INTO scanner_news(id,provider,collected_at,content_hash,news_category)
            VALUES (?,'wire',?,?, 'company')""", [(9, stamp, 'a'*20), (10, stamp, 'b'*20)])
        one = dict(news_id=8, version='v1', tickers=['SYN', 'OFF'], title='secret copy')
        changed = dict(news_id=9, version='v1', tickers=['UNKNOWN'])
        withheld = dict(news_id=10, version='b'*20, tickers=['SYN.B'])
        page = dict(version=1, destination='watchlist_news', articles=[one, changed, withheld],
                    published_articles=[one, one, changed])
        conn.executemany('INSERT INTO scanner_telegram_outbox VALUES (?,?,?,?,?,?,?)', [
            ('digest-one', 'news_digest', 'sent', stamp, stamp, None, json.dumps(page)),
            ('digest-two', 'news_digest', 'sent', stamp, stamp, None, json.dumps({**page, 'published_articles': []})),
            ('watchlist-news:10:'+'b'*20+':SYN.B', 'watchlist_news', 'news_digest_member', stamp, None, None, 'digest-one'),
        ])
        conn.execute('PRAGMA query_only=ON')
        data = build(conn, AT)
    assert data['source_yield'] == dict(partial=True, unlinked_articles=1, unlinked_digest_pages=1, rows=[
        dict(provider='sec', first_published=1, topics={'market_news': 1, 'stock_news': 1},
             categories={'macro': 1}, watched_tickers=0),
        dict(provider='wire', first_published=1, topics={'watchlist_news': 1},
             categories={'company': 1}, watched_tickers=1),
    ])
    assert 'secret copy' not in str(data)
    assert all(row['route'] != 'watchlist_news' for row in data['delivery']['rows'])
