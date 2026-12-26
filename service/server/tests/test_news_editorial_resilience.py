"""Synthetic end-to-end checks, including retained headline shapes; never use a live destination."""
import json
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import news_delivery_watch as watch
import news_pipeline as pipeline
import news_quality
import news_source_signals as signals
import sec_intelligence as sec
from news_events.yahoo_metadata import normalize_news
from news_publication_gate import decide, FLAG
from test_sec_intelligence import isolated


NOW = datetime(2026, 12, 23, 16, tzinfo=timezone.utc)
CASH = 'Coinbase says platform bug let attackers take corporate cash as analysts trace $80M'
SECTOR = 'JUST IN: 🇨🇳 Over 50 Chinese payment firms hit by AI cyberattack as hackers steal millions of yuan.'
TELCO = ("JUST IN: 🇨🇦 Canada's second-largest telecom company 'Rogers' hit by cyberattack "
         "potentially exposing customers' names, addresses, emails, phone numbers and account numbers.")
ADVICE = 'Now, right after the downgrade, is not the time to buy Nvidia'
AWARD = 'Michael Dell Wins CEO of the Year. The Last Winner’s Stock Fell 47%'
SCHOOL = 'Southeast Asia bucks global downtrend in test scores as AI challenges rise'


@pytest.fixture
def news(monkeypatch):
    for k, v in {
        FLAG: 'true', 'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
        'AI_INFERENCE_MODE': 'ollama_first', 'AI_OPENROUTER_FALLBACK_ENABLED': 'false',
        'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true',
        'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true', 'TELEGRAM_CHAT_ID': '-100123',
        'TELEGRAM_MARKET_NEWS_THREAD_ID': '21', 'STOCK_SCANNER_TELEGRAM_ENABLED': 'true',
    }.items():
        monkeypatch.setenv(k, v)


@pytest.fixture
def feed(news, monkeypatch):
    from test_news_pipeline import NewsPipelineIntegrationTests
    import database
    monkeypatch.setattr(database, 'DATABASE_URL', '')
    case = NewsPipelineIntegrationTests(methodName='runTest')
    case.setUp()
    try:
        yield case
    finally:
        case.tearDown()
        case.doCleanups()


def test_revalidated_prior_only_news_only(isolated, news, monkeypatch):
    from requests import ReadTimeout
    import stock_scanner
    cik = '0000000001'
    original = NOW - timedelta(days=2)
    sid, _ = sec.save_universe({sym:dict(company=sym, indexes=['S&P 500']) for sym in ('TEST','ALT','OLD')},
                               {cik:['TEST','ALT','OLD']}, original)
    issuers = {cik:['TEST','ALT'], '0000000002':['ALT','OLD']}
    monkeypatch.setattr(stock_scanner, 'load_universe', Mock(side_effect=ReadTimeout))
    monkeypatch.setattr(sec, '_user_agent', lambda: 'Synthetic')
    remote = Mock(return_value=(None, {}))
    monkeypatch.setattr(sec, 'fetch', remote)
    lookup = Mock(return_value=issuers)
    monkeypatch.setattr(pipeline, '_sec_ticker_map', lookup)
    result = sec.discover_cycle(NOW)
    assert result['status']=='degraded' and result['universe_source']=='revalidated_prior'
    assert result['issuer_count']==1 and result['universe_snapshot_id']==sid
    assert set(lookup.call_args.kwargs['universe']) == {'TEST','ALT','OLD'}
    assert sec._revalidate_prior({'ALT':cik,'OLD':cik,'TEST':cik},issuers)=={'TEST':cik}
    assert remote.call_count==1
    with isolated() as conn:
        assert conn.execute('SELECT count(*) n FROM si_universe_snapshots').fetchone()['n']==1
    with pytest.raises(ReadTimeout):
        sec.discover_cycle(original+timedelta(days=7,seconds=1))
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE','paper')
    with pytest.raises(ReadTimeout):
        sec.discover_cycle(NOW)


@pytest.mark.parametrize('title', [ADVICE, AWARD, SCHOOL])
def test_noise_precedes_specialist_and_numeric_detail(title):
    assert decide(dict(title=title,provider='yahoo_priority'),'stock_news').disposition=='hold'


@pytest.mark.parametrize('title', [CASH, SECTOR, TELCO])
def test_incidents_preserve_qualifiers(title):
    row = dict(title=title, provider='telegram_channels')
    result = decide(row,'market_news')
    assert result.disposition=='direct' and result.evidence==title
    assert result.reason == ('reported_attack_possible_exposure' if title==TELCO else 'reported_cyber_disruption')
    assert not signals.incident(title,'The company denied the report.')
    assert not signals.incident('Rumors: '+title)
    assert not signals.incident('In 2022 '+title)


@pytest.mark.parametrize('title', [
    'Nova signs a multi-year supply agreement with Vector',
    'Vector selects Nova as its exclusive supplier of processors',
    'Nova begins commercial shipments of a new processor',
    'Nova receives export license for advanced processors',
    'Nova raises full-year revenue forecast to $5 billion',
])
def test_dynamic_subject_for_new_watchlist_ticker(title):
    row=dict(title=title,provider='yahoo_priority',scope='watchlist')
    assert decide(row,'watchlist_news',watched=[('NOVA','Nova Corporation')]).disposition in ('direct','digest')
    assert decide(row,'watchlist_news',watched=[('ZZXY','Unrelated Group')]).disposition=='hold'


@pytest.mark.parametrize('title', [
    'Vector signs a supply agreement with Unrelated after Nova shares fall',
    'Vector may sign a supply agreement with Nova',
    'Vector denies it signs a contract with Nova',
    'Vector wins a contract with Unrelated as Nova shares rise',
])
def test_no_implied_customer(title):
    assert not signals.issuer_action(title,lambda s:'Nova' in s)


def test_same_article_summary():
    def item(**content):
        source=dict(providerPublishTime=100,relatedTickers=['NOVA'],title='Nova signs a contract',
                    link='https://example.test/news',uuid='a',content=dict(title='Nova signs a contract',**content))
        return normalize_news({'news':[source]},'NOVA','Nova',5,110)[0]
    assert 'source_excerpt' not in item(id='b',summary='other story')
    assert item(id='a',description='same story')['source_excerpt']=='same story'


def test_single_optional_review(news,monkeypatch):
    title = 'My take on the future of Nova'
    row=dict(id=1,scope='universe',title=title,provider='yahoo_priority')
    draft=dict(title_he='דעתי על עתידה של חברת נובה',summary_he='',interpretation_he='',opinion_quote='My take')
    mock=Mock(return_value=draft)
    monkeypatch.setattr(news_quality,'news_call',mock)
    monkeypatch.setattr(news_quality,'_public_duplicate',lambda *a:0)
    result=news_quality.translate_public_news(row,explain=True)
    assert result['_source_opinion'] and mock.call_count==1
    assert 'opinion_quote' in mock.call_args.kwargs['schema']['properties']
    assert not signals.quoted_opinion(title,'','I believe')
    assert not signals.quoted_opinion(title,'Nova raises revenue guidance','My take')


def test_offline_maintenance_preserves_fresh_and_skips_stale_and_noise(feed,monkeypatch):
    monkeypatch.setattr('news_local_backoff.remaining',lambda:120)
    monkeypatch.setattr('news_pipeline._public_queue_after_job',0)
    rows=[dict(feed.item('yahoo_priority','https://example.test/'+str(i),'NOVA'),
               title=title,source_excerpt='') for i,title in enumerate([AWARD,CASH,'Nova wins supply contract'])]
    rows[-1]['published_at']=pipeline._z(feed.clock-timedelta(hours=8))
    pipeline.ingest_items(rows,feed.clock)
    pipeline.maintain_offline_queue(feed.clock)
    status={r['title']:r['analysis_status'] for r in feed.rows('SELECT title,analysis_status FROM scanner_news')}
    assert status[AWARD]=='rejected' and status[CASH]=='pending_analysis'
    assert status[rows[-1]['title']]=='stale_skipped'
    assert not feed.rows('SELECT * FROM scanner_news_jobs WHERE attempts>0')
    assert not feed.rows('SELECT * FROM scanner_telegram_outbox')
    assert not pipeline.NEWS_ANALYSIS_LOCK.locked()


def test_full_offline_delivery(feed,monkeypatch):
    import scanner_engine
    send=Mock(return_value='sent')
    monkeypatch.setattr('stock_scanner.send_telegram',send)
    monkeypatch.setattr('stock_scanner.settings',lambda:{'telegram_enabled':True})
    monkeypatch.setattr(scanner_engine,'now_z',lambda:pipeline._z(feed.clock))
    clock=Mock(wraps=datetime)
    clock.now.return_value=feed.clock
    monkeypatch.setattr(scanner_engine,'datetime',clock)
    title='Over 50 Chinese payment firms hit by AI cyberattack as hackers steal millions of yuan.'
    he='יותר מ־50 חברות תשלומים סיניות נפגעו במתקפת סייבר והאקרים גנבו מיליוני יואן'
    item=dict(feed.item('telegram_channels'),title=title,source_excerpt='')
    for _ in range(2):
        pipeline.ingest_items([item],feed.clock)
        pipeline.analyze_news_jobs(analyzer=lambda rows:[
            dict(id=n['id'], title_he=he,summary_he='',interpretation_he='',related=True,
                 _public_translation_only=True,quality_version=news_quality.PUBLIC_EDITORIAL_VERSION)
            for n in rows],at=feed.clock)
        scanner_engine.process_telegram_outbox()
    assert send.call_count==1 and send.call_args.args[2]=='market_news'
    assert he in send.call_args.args[0]


def test_aggregate_incident_resets_and_ignores_holiday_and_outage():
    m=dict(sources=0,sec=False,copies=0,short=0,scored=0,unclear=0,ready=True,
           bounded=True,phase1=True,received=300,sent=0,aged=0,missed=0,watch=3)
    assert not watch.advance({}, m, NOW,False)[0]['streaks']
    assert not watch.advance({},dict(m,ready=False),NOW,True)[0]['streaks']
    state={}
    for i in range(6):
        state,alert=watch.advance(state,m,NOW+timedelta(minutes=i*10),True)
        assert bool(alert)==(i==2)
    assert alert==[]
    for i in (6,7):
        state,_=watch.advance(state,dict(m,received=0,watch=0),NOW+timedelta(minutes=i*10),True)
    assert not state['active']


def test_admin_outbox_once(isolated,news,monkeypatch):
    monkeypatch.setenv('AI_TRADER_CLOUD','true')
    monkeypatch.setenv('AI_TRADER_ROLE','telegram')
    monkeypatch.setenv('SEC_INTELLIGENCE_MODE','paper')
    with isolated() as conn:
        conn.execute('CREATE TABLE admin_alerts(dedupe_key TEXT PRIMARY KEY,message TEXT,created_at TEXT)')
        conn.execute('INSERT INTO si_checkpoints(issuer_cik,last_checked_at) VALUES(?,?)',
                     ('0000000001',sec._z(NOW-timedelta(days=2))))
    for i in (0,1,10,20,30):
        watch.check(NOW+timedelta(minutes=i))
    with isolated() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM admin_alerts WHERE dedupe_key LIKE 'news-quality:%'").fetchone()['n']==1
        assert not conn.execute('SELECT * FROM scanner_telegram_outbox').fetchall()


def test_offline_receipt_is_scoped_to_exact_delivery(feed, monkeypatch):
    from news_publication_receipts import evidence, remember
    import database
    monkeypatch.setattr('news_local_backoff.remaining',lambda:120)
    monkeypatch.setattr('news_pipeline._public_queue_after_job',0)
    item=dict(feed.item('telegram_channels'),title=SECTOR,source_excerpt='')
    pipeline.ingest_items([item],feed.clock)
    row=feed.rows('SELECT * FROM scanner_news')[0]
    with database.get_db_connection() as conn:
        receipt=evidence(row,SECTOR,'market_news',(),0)
        assert receipt is not None
        remember(conn,[receipt],feed.clock)
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID','22')
    pipeline.maintain_offline_queue(feed.clock)
    assert feed.rows('SELECT status FROM scanner_news_jobs')[0]['status']=='pending'
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID','21')
    pipeline.maintain_offline_queue(feed.clock)
    assert feed.rows('SELECT status,attempts FROM scanner_news_jobs')==[dict(status='done',attempts=0)]
    assert not feed.rows('SELECT * FROM scanner_telegram_outbox')


def test_qualified_incident_translation(news,monkeypatch):
    valid = 'חברת התקשורת נפגעה במתקפת סייבר ויש חשש לחשיפת פרטי הלקוחות'
    assert signals.incident_copy_supported(TELCO, valid)
    assert not signals.incident_copy_supported(TELCO, 'במתקפת סייבר נחשפו כל פרטי הלקוחות')
    assert not signals.incident_copy_supported(CASH, 'החברה אישרה הפסד של 80 מיליון דולר')
    assert signals.incident_copy_supported(CASH, 'לפי החברה נגנבו כספים ואנליסטים מתחקים אחר 80 מיליון דולר')
    monkeypatch.setattr(news_quality,'news_call',Mock(return_value=dict(
        title_he='חברת התקשורת אישרה כי נחשפו מספרי החשבונות של הלקוחות במתקפת סייבר',
        summary_he='',interpretation_he='')))
    with pytest.raises(ValueError,match='news_incident_qualifier_missing'):
        news_quality.analyze_one(dict(title=TELCO,id=9,scope='market',provider='telegram_channels'))


def test_material_priority_overlap_and_fairness(isolated, news):
    with isolated() as conn:
        rows = [dict(scope='market', title=t, published_at='2026-12-23T14:30:00Z') for t in
                ('An undated report about a local charity', SECTOR)]
        assert pipeline._prefer_fresh_public(conn,rows,'2026-12-23T15:00:00Z',False)[0]==rows[1]
        assert pipeline._prefer_fresh_public(conn,rows,'2026-12-23T15:00:00Z',True)==rows
        personal = [dict(rows[0],signal_id=3),rows[1]]
        assert pipeline._prefer_fresh_public(conn,personal,'2026-12-23T15:00:00Z',False)==personal


def test_wire_fetch_scoped_to_verified_watchlist_and_capped(feed, monkeypatch):
    import scanner_engine
    from news_events import yahoo_press_release as wire
    scanner_engine.set_news_watchlist('NOVA', 'Nova Corporation')
    monkeypatch.setattr(pipeline,'_priority_tickers',lambda *a:([('NOVA','Nova Corporation')],{},'fixture'))
    articles=[dict(feed.item('yahoo_priority','https://finance.yahoo.com/news/announcement-'+str(i)+'.html','NOVA'),
                   title='Nova wins a multi-year supply contract with Vector '+str(i),
                   publisher='GlobeNewswire',source_excerpt='',age_hours=1,provider_tickers=['NOVA']) for i in range(5)]
    monkeypatch.setattr('news_events.yahoo_metadata.fetch_news',lambda *a:articles)
    lookup=Mock(return_value='The verified release body.')
    monkeypatch.setattr(wire,'load',lookup)
    result = pipeline._fetch_yahoo_priority({},feed.clock)
    assert lookup.call_count==3
    assert len(result['items'])==5
    assert sum(r['source_kind']==wire.SOURCE_KIND for r in result['items'])==3
    assert wire.candidate(dict(articles[0],url='https://untrusted.test/a.html')) is None


@pytest.mark.parametrize('title', ['Nova supplier Beta signs a contract with Delta',
                                  'Nova partner Beta secures a supply agreement with Delta',
                                  'Vector begins shipments of equipment to Nova after earnings'])
def test_no_incidental_subject(title):
    assert not signals.issuer_action(title, lambda part:'Nova' in part)


def test_same_seller_separate_lots():
    from sec_activity_topics import _insider_text
    from test_sec_activity_topics import _parsed_purchase
    tx = dict(_parsed_purchase('<isDirector>true</isDirector>'),transaction_code='S',acquired_disposed='D')
    rendered = _insider_text([tx, dict(tx, price='14.00')], NOW.date())
    assert rendered.count('אותו מדווח') == 1
    assert rendered.count('מכירה') == 2
    assert '12.5' in rendered and '14' in rendered


def test_independent_alert_while_one_component_is_stalled():
    m=dict(sources=0,sec=True,copies=0,short=0,scored=0,unclear=0,ready=True,
           bounded=True,phase1=True,received=3,sent=0,aged=0,missed=0,watch=0)
    state={}
    for i in range(7):
        state,alert=watch.advance(state,dict(m,aged=15 if i>=3 else 0),NOW+timedelta(minutes=i*10),True)
        assert bool(alert)==(i in {2,5})


@pytest.mark.parametrize('reverse',[False,True])
def test_dated_distribution_renewal_reaches_watchlist_once(feed, monkeypatch,reverse):
    import scanner_engine
    monkeypatch.setenv('TELEGRAM_PERSONAL_NEWS_THREAD_ID','22')
    monkeypatch.setenv('TELEGRAM_NEWS_SINGLE_POSTS_ENABLED','true')
    send=Mock(return_value='sent')
    monkeypatch.setattr('stock_scanner.send_telegram',send)
    monkeypatch.setattr(scanner_engine,'now_z',lambda:pipeline._z(feed.clock))
    clock=Mock(wraps=datetime)
    clock.now.return_value=feed.clock
    monkeypatch.setattr(scanner_engine,'datetime',clock)
    scanner_engine.set_news_watchlist('GOOGL','Alphabet Inc.')
    monkeypatch.setattr('stock_scanner.settings',lambda:{'telegram_enabled':True})
    stories=[
        ('Opera and Google Renew Search Distribution Agreement','אופרה וגוגל חידשו את הסכם הפצת החיפוש'),
        ('Opera Renews Non-US Search Deal With Google Through Next Year',
         'אופרה חידשה את הסכם החיפוש עם גוגל מחוץ לארה״ב עד סוף השנה הבאה'),
    ]
    for i,(title,he) in enumerate(stories[::-1] if reverse else stories):
        item=dict(feed.item('yahoo_priority',f'https://example.test/article/{i}','GOOGN'),
                  tickers=['GOOGN','OPRA'],title=title,source_excerpt='')
        pipeline.ingest_items([item],feed.clock)
        pipeline.analyze_news_jobs(analyzer=lambda rows:[
            dict(id=n['id'],title_he=he,summary_he='',interpretation_he='',related=True,
                 quality_version=news_quality.PUBLIC_EDITORIAL_VERSION) for n in rows],at=feed.clock)
        scanner_engine.process_telegram_outbox()
    assert send.call_count==1, feed.rows('SELECT status,last_error FROM scanner_news_jobs')
    assert send.call_args.args[2]=='watchlist_news'
    assert 'השנה הבאה' in send.call_args.args[0] and 'GOOGN' not in send.call_args.args[0]


@pytest.mark.parametrize('title',[
    'Vector may renew a distribution agreement with Nova through next year',
    'Vector renews search distribution agreement with Nova Supplier for two years',
    'Vector renews licensing agreement with Nova through 2020',
    'Vector renews supply agreement with Nova',
])
def test_renewal_requires_confirmed_term_and_named_parties(title):
    assert signals.renewal(title) is None


def test_renewal_key_separates_term_product_and_counterparty():
    from news_watchlist_editorial import decision
    def key(title):
        return decision(dict(title=title),'NOVA','Nova Corporation')[1].identity
    first='Vector Renews Distribution Deal with Nova for Five Years'
    assert key(first)==key(first.replace('Renews','Extends').replace('Deal','Agreement'))
    assert key(first)!=key(first.replace('Five','Two'))
    assert key(first)!=key(first.replace('Distribution','Supply'))
    assert key(first)!=key(first.replace('Vector','Acme'))
