"""Exact-head review regressions. No real providers, models, Telegram or trades."""
import json
from datetime import timedelta
from unittest.mock import Mock

import pytest

from test_news_editorial_consolidated import NOW, MRNA, COST_BODY, row
from test_news_editorial_resilience import news, feed, CASH
from test_sec_intelligence import isolated
from news_publication_gate import decide
from news_public_noise import public_noise_reason
import news_pipeline as pipeline
import news_source_signals as signals


@pytest.mark.parametrize('summary', ['', 'The investigational treatment improved a metabolic endpoint.'])
def test_clinical_wire_candidate_verified_before_recap_gate(feed, monkeypatch, summary):
    from news_events import yahoo_press_release as wire
    item = dict(feed.item('yahoo_priority', 'https://finance.yahoo.com/news/issuer-release.html','MRNA'),
                publisher='GlobeNewswire',title=MRNA,source_excerpt=summary,age_hours=1,provider_tickers=['MRNA'])
    monkeypatch.setattr(pipeline,'_priority_tickers',lambda *a:([('MRNA','Moderna')],{},'fixture'))
    monkeypatch.setattr('news_events.yahoo_metadata.fetch_news',lambda *a:[item])
    lookup=Mock(return_value='The verified issuer release reports a 54% reduction in crises in the pivotal study.')
    monkeypatch.setattr(wire,'load',lookup)
    result=pipeline._fetch_yahoo_priority({},feed.clock)
    assert lookup.call_count == 1
    enriched=result['items'][0]
    assert enriched['source_kind']==wire.SOURCE_KIND and enriched['source_excerpt']==lookup.return_value
    assert not public_noise_reason(enriched)
    assert decide(enriched,'stock_news').disposition in ('direct','digest')


@pytest.mark.parametrize('title', [
    "Costco's supplier has filed for Chapter 11 bankruptcy",
    "Supplier to Costco and Nordstrom files for Chapter 11 bankruptcy",
    "Costco and Nordstrom supplier files Chapter 11 bankruptcy",
    "Costco vendor seeks bankruptcy protection",
])
def test_alternative_unnamed_supplier_not_customer(title):
    source=row(title,COST_BODY)
    assert not pipeline._notification_subject(source,'COST','Costco',watchlist=True,allow_question=True)
    assert decide(source,'stock_news').disposition=='hold'


def test_named_supplier_without_apposition_commas():
    title='Costco supplier Savvy Cie files for Chapter 11 bankruptcy'
    assert not pipeline._notification_subject(row(title), 'COST','Costco',watchlist=True)
    assert pipeline._notification_subject(row(title),'SAVV','Savvy Cie',watchlist=True)
    assert decide(row(title,COST_BODY),'stock_news').disposition=='hold'
    assert pipeline._notification_subject(row('Costco files for Chapter 11 bankruptcy'),'COST','Costco')


def test_legacy_redated_snapshot_not_eligible_for_fallback(isolated,news):
    import sec_intelligence as sec
    m={'ABC':dict(company='Acme',indexes=['S&P 500'],mapping='verified',issuer_cik='0000000001')}
    d6=NOW-timedelta(days=2)
    with isolated() as conn:
        conn.execute('INSERT INTO si_universe_snapshots VALUES(?,?,?,?)',
                     (sec._hash(d6.date().isoformat(),m),sec._z(d6),json.dumps(['sp500','nasdaq100']),json.dumps(m)))
    assert sec._prior_issuers(NOW)==(None,{})
    members={'ABC':dict(company='Acme',indexes=['S&P 500'])}
    # Same-day matching legacy identity must not collide with a new verified observation.
    sid,_=sec.save_universe(members,{'0000000001':['ABC']},d6)
    assert sid!=sec._hash(d6.date().isoformat(),m)
    assert sec._prior_issuers(NOW)==(sid,{'ABC':'0000000001'})
    assert sec._prior_issuers(d6+timedelta(days=7, seconds=1))==(None,{})


@pytest.mark.parametrize('ids,url',[
    (('a','b'),'https://example.test/news'),
    (('a','a'),'https://example.test/another'),
])
def test_conflicting_yahoo_identity_rejects_nested_summary(ids,url):
    from news_events.yahoo_metadata import normalize_news
    item=dict(providerPublishTime=100,relatedTickers=['NOVA'],title='Nova signs contract',
              link='https://example.test/news',uuid=ids[0],
              content=dict(title='Nova signs contract',id=ids[1],canonicalUrl={'url':url},summary='Not this article'))
    assert 'source_excerpt' not in normalize_news({'news':[item]},'NOVA','Nova',5,110)[0]


@pytest.mark.parametrize('title',[
    'Nova signs a supply contract with a supplier',
    'Nova signs a supply agreement with a major global vendor',
    'Nova wins a contract from an unnamed company',
])
def test_unspecified_contract_counterparty_needs_terms(title):
    assert not signals.issuer_action(title,lambda s:s=='Nova')
    result=decide(row(title,scope='watchlist'),'watchlist_news',watched=[('NOVA','Nova Corporation')])
    assert result.disposition in ('hold','review')


def test_estimate_attribution_is_bound_to_each_amount(news,monkeypatch):
    import news_quality
    good='לפי החברה נגנבו כספים ואנליסטים מתחקים אחר 80 מיליון דולר'
    bad='אנליסטים העריכו את האירוע. החברה אישרה הפסד של 80 מיליון דולר'
    assert signals.incident_copy_supported(CASH,good)
    assert not signals.incident_copy_supported(CASH,bad)
    draft=dict(title_he=good,summary_he='החברה אישרה הפסד של 80 מיליון דולר',interpretation_he='')
    monkeypatch.setattr(news_quality,'news_call',Mock(return_value=draft))
    monkeypatch.setattr(news_quality,'_public_duplicate',lambda *a:0)
    with pytest.raises(ValueError,match='news_incident_qualifier_missing'):
        news_quality.translate_public_news(dict(id=1,scope='market',title=CASH,provider='telegram_channels'),explain=True)


def test_general_silence_not_masked_by_analyst_messages(isolated,news,monkeypatch):
    import news_delivery_watch as watch
    monkeypatch.setenv('AI_TRADER_CLOUD','true')
    monkeypatch.setenv('AI_TRADER_ROLE','telegram')
    monkeypatch.setenv('SEC_INTELLIGENCE_MODE','off')
    monkeypatch.setattr('scanner_engine.market_session_state',lambda _: {'is_open':True})
    stamp=(NOW-timedelta(minutes=40)).isoformat()
    with isolated() as conn:
        conn.execute('CREATE TABLE admin_alerts(dedupe_key TEXT PRIMARY KEY,message TEXT,created_at TEXT)')
        for i in range(10):
            conn.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                            fetched_at,analysis_status,provider) VALUES(?,'market',?,'Fixture','https://example.test/',
                            ?,?,'pending_analysis','telegram_channels')""",
                         (str(i),f'Federal Reserve cuts rates by {25+i} basis points',stamp,stamp))
        conn.execute("""INSERT INTO scanner_telegram_outbox(dedupe_key,event_type,message,status,next_attempt_at,created_at,sent_at)
            VALUES('analyst-fixture','analyst_update','Fixture','sent',?,?,?)""",(stamp,stamp,stamp))
    for step in range(3):
        at=NOW+timedelta(minutes=10*step)
        with isolated() as conn:
            conn.execute("""INSERT INTO scanner_settings(key,value_json,updated_at) VALUES(?,?,?)
                  ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at""",
                  ('ollama_connectivity_watch_v1',json.dumps(dict(status='ready',last_check_at=at.isoformat())),at.isoformat()))
        checked=watch.check(at)
        assert checked['metrics']['general_candidates']>=10
        assert checked['streaks']['general_silent']==step+1
    with isolated() as conn:
        assert conn.execute("SELECT count(*) n FROM admin_alerts WHERE dedupe_key LIKE 'news-quality:%'").fetchone()['n']==1


def test_translation_model_fallback_evidence(isolated,news,monkeypatch):
    import news_delivery_watch as watch
    monkeypatch.setenv('AI_OPENROUTER_FALLBACK_ENABLED','true')
    monkeypatch.setenv('OPENROUTER_NEWS_MODEL','provider/analysis')
    monkeypatch.setenv('OPENROUTER_TRANSLATION_MODEL','provider/translation')
    with isolated() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS ai_call_usage
            (call_id TEXT PRIMARY KEY,task TEXT,parent_task TEXT,model TEXT,timestamp TEXT,success INTEGER,generation_id TEXT)""")
        conn.execute('INSERT INTO ai_call_usage VALUES(?,?,?,?,?,?,?)',
                     ('x','news_translation','news_translation','provider/translation',
                      (NOW-timedelta(minutes=1)).isoformat(),1,'gen-translation'))
        assert watch._fallback_ready(conn,NOW)
        monkeypatch.setenv('AI_OPENROUTER_FALLBACK_ENABLED','false')
        assert not watch._fallback_ready(conn,NOW)


@pytest.mark.parametrize('publisher,url,age',[
    ('Unverified Opinion','https://finance.yahoo.com/news/issuer-release.html',1),
    ('GlobeNewswire','https://example.org/news/issuer-release.html',1),
    ('GlobeNewswire','https://finance.yahoo.com/news/issuer-release.html',5),
])
def test_unverified_clinical_wire_never_fetches_or_escapes_hold(feed,monkeypatch,publisher,url,age):
    from news_events import yahoo_press_release as wire
    item=dict(feed.item('yahoo_priority',url,'MRNA'),publisher=publisher,title=MRNA,
              source_excerpt='',age_hours=age,provider_tickers=['MRNA'])
    monkeypatch.setattr(pipeline,'_priority_tickers',lambda *a:([('MRNA','Moderna')],{},'fixture'))
    monkeypatch.setattr('news_events.yahoo_metadata.fetch_news',lambda *a:[item])
    lookup=Mock(return_value='Do not use')
    monkeypatch.setattr(wire,'load',lookup)
    result=pipeline._fetch_yahoo_priority({},feed.clock)
    assert lookup.call_count==0
    assert public_noise_reason(result['items'][0])=='public_news_trial_recap_without_new_release'


def test_supplier_intake_does_not_assign_customer_symbols(feed,monkeypatch):
    item=dict(feed.item('yahoo_priority','https://finance.yahoo.com/news/supplier.html','COST'),
              title='Costco supplier Savvy Cie files for Chapter 11 bankruptcy',source_excerpt='',
              provider_tickers=['COST','SAVV'],age_hours=1)
    monkeypatch.setattr(pipeline,'_priority_tickers',lambda *a:([('COST','Costco'),('SAVV','Savvy Cie')],{},'fixture'))
    monkeypatch.setattr('news_events.yahoo_metadata.fetch_news',lambda *a:[item])
    result=pipeline._fetch_yahoo_priority({},feed.clock)
    assert result['metrics']['rejected_assignment']==1
    assert len(result['items'])==1 and result['items'][0]['tickers']==['SAVV']
    title='Costco, Nordstrom jewelry supplier files for Chapter 11 bankruptcy'
    assert not pipeline._notification_subject(row(title),'COST','Costco')
    assert public_noise_reason(dict(row(title),provider='telegram_channels'))


@pytest.mark.parametrize('ids,url',[
    (('a','a'),'https://example.test/news'),
    (('a',None),'https://example.test/news'),
    (('a','a'),None),
])
def test_matching_article_identity_retains_same_article_summary(ids,url):
    from news_events.yahoo_metadata import normalize_news
    item=dict(providerPublishTime=100,relatedTickers=['NOVA'],title='Nova signs contract',
              link='https://example.test/news',uuid=ids[0],
              content=dict(title='Nova signs contract',id=ids[1],
                           canonicalUrl={'url':url} if url else None,summary='Same article'))
    assert normalize_news({'news':[item]},'NOVA','Nova',5,110)[0]['source_excerpt']=='Same article'


@pytest.mark.parametrize('title',[
    'Nova signs a supply contract with Vector',
    'Nova signs a multi-year supply agreement with Vector',
    'Nova signs a $500 million contract with a supplier',
])
def test_named_and_material_contracts_still_eligible(title):
    assert signals.issuer_action(title,lambda s:s=='Nova')
    assert decide(row(title,scope='watchlist'),'watchlist_news',
                  watched=[('NOVA','Nova Corporation')]).disposition in ('direct','digest')


def test_estimate_alternate_scale_and_actual_confirmed_amount():
    bad='החברה אישרה הפסד של 80,000,000 דולר'
    assert not signals.incident_copy_supported(CASH,bad)
    assert signals.incident_copy_supported(CASH,'החוקרים מתחקים אחר 80 מיליון דולר')
    assert signals.incident_copy_supported(CASH,'80 מיליון דולר לפי הערכת אנליסטים')
    assert not signals.incident_copy_supported(CASH,'אנליסטים העריכו את האירוע והחברה אישרה הפסד של 80 מיליון דולר')
    confirmed='Coinbase confirms hackers stole $80 million in corporate cash'
    assert signals.incident_copy_supported(confirmed,'החברה אישרה הפסד של 80 מיליון דולר')
    assert not signals.estimated_amounts_supported(
        'Analysts estimated losses at $80 million after the cyberattack','',bad)
    assert signals.estimated_amounts_supported(
        'Company confirms a breach','Analysts estimate revenue at $80 million.',bad)


def test_unsafe_estimate_retained_copy_cannot_queue(isolated,news):
    from news_hourly_digest import queue_or_send
    from news_public_importance import outbox_publication_check
    good='לפי החברה נגנבו כספים ואנליסטים מתחקים אחר 80 מיליון דולר'
    bad='החברה אישרה הפסד של 80 מיליון דולר'
    with isolated() as conn:
        cur=conn.cursor()
        cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,title_he,publisher,url,published_at,fetched_at,
            provider,content_hash,analysis_status,quality_version)
            VALUES('fixture','market',?,?,'Fixture','https://example.test/',?,?,'telegram_channels','v1','public_translated',4)""",
            (CASH,good,NOW.isoformat(),NOW.isoformat()))
        item=dict(conn.execute('SELECT * FROM scanner_news WHERE id=?',(cur.lastrowid,)).fetchone())
        key=f"market-news:{item['id']}:v1"
        assert not queue_or_send(cur,item,key,'market_news',good+'\\n'+bad,NOW,title=good,detail=bad)
    assert outbox_publication_check(dict(dedupe_key=key,event_type='market_news',message=bad)) == (
        False,'news_incident_qualifier_missing')


def test_per_topic_signal_conservative_controls():
    import news_delivery_watch as watch
    supply=dict(sources=0,sec=False,copies=0,short=0,scored=0,unclear=0,ready=True,bounded=True,
                phase1=True,received=300,sent=25,aged=0,missed=0,watch=0,
                general_enabled=True,general_candidates=10,general_sent=0,general_delivery_unknown=0,
                destinations={'analyst_update':25})
    assert watch.advance({},supply,NOW,True)[0]['streaks']=={'general_silent':1}
    for override in ({'general_candidates':0},{'general_sent':1},{'general_delivery_unknown':1},
                     {'ready':False},{'general_enabled':False}):
        assert 'general_silent' not in watch.advance({},dict(supply,**override),NOW,True)[0]['streaks']
    assert 'general_silent' not in watch.advance({},supply,NOW,False)[0]['streaks']


def test_direct_analyst_reroute_not_general_and_unknown_version_does_not_prove_silence(news,monkeypatch):
    import news_delivery_watch as watch
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED','true')
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_THREAD_ID','22')
    title='Morgan Example raises Nova price target from $100 to $130'
    src=dict(row(title),id=1,content_hash='v1',analysis_status='public_translated')
    notice=dict(event_type='stock_news',dedupe_key='stock-news:1:v1:NOVA',message='Fixture')
    assert watch._direct_delivery_topic(notice,{'1':src})=='analyst_update'
    assert watch._direct_delivery_topic(notice,{'1':dict(src,content_hash='new')}) is None
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID','23')
    source=dict(row('🇨🇦 Canada: Core Retail Sales MoM +0.4%'),scope='market',analysis_status='pending_analysis')
    assert not watch._general_candidate(source,{},NOW)
