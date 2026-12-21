"""Cloud adapter: canonical jobs use the existing budget and durable outbox.

No trading writes; scanner_news is a presentation projection only. Final stock
review continues to use the scanner's independent input, never this projection.
Existing collectors retain their own checkpoint/backoff and session ownership.
"""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from .control import active, state
from .model import timestamp, event_type, canonical_url
from .store import Store
from .engine import Pipeline, route
from .bridge import scanner_identity_catalog, effective_policy
from .providers import Config, ExistingProvider


def now():return datetime.now(timezone.utc)


def connect():
    from database import get_db_connection
    return get_db_connection()


def membership(cursor=None):
    own=cursor is None;c=cursor or connect()
    try:
        held={r['ticker'] for r in c.execute("SELECT DISTINCT ticker FROM scanner_trades WHERE status='open' AND remaining_quantity>0 AND is_shadow=0")}
        watched={r['ticker'] for r in c.execute('SELECT ticker FROM scanner_news_watchlist WHERE enabled=1')}
        return held,watched
    finally:
        if own:c.close()


def pipeline():
    from news_pipeline import ROOT, SEC_MAP_CACHE, feed_settings, _float_env, _int_env
    cache=json.loads((ROOT/'.runtime/stock-universe.json').read_text(encoding='utf-8'))
    if not cache.get('members'):raise RuntimeError('canonical_universe_missing')
    sec=json.loads(SEC_MAP_CACHE.read_text(encoding='utf-8')) if SEC_MAP_CACHE.exists() else {}
    universe=scanner_identity_catalog(cache,sec)
    with connect() as c:
        for row in c.execute("SELECT ticker,company FROM scanner_trades WHERE status='open' AND is_shadow=0 UNION SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1"):
            universe.setdefault(row['ticker'],{'company':row['company']})
    cfg=feed_settings()
    policy=effective_policy(cfg,_float_env('STOCK_SCANNER_GENERAL_NEWS_MIN_RELEVANCE',.3,.3,1),
        _int_env('STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS',6,1,24),
        cfg['scan_bridge_max_age'],_int_env('STOCK_SCANNER_NEWS_FEED_MAX_AGE_HOURS',168,24,720),
        market_low_materiality_relevance=(
            _float_env('STOCK_SCANNER_GENERAL_NEWS_LOW_MATERIALITY_MIN_RELEVANCE',.90,.80,1)
            if os.getenv('STOCK_SCANNER_GENERAL_NEWS_LOW_MATERIALITY_ENABLED','true').lower()=='true'
            else None),
        market_briefs_enabled=os.getenv('NEWS_EVENTS_MARKET_BRIEFS_ENABLED','').strip().lower()=='true')
    control=state()
    if control['mode']!='canonical' or not control['not_before']:raise RuntimeError('canonical_not_activated')
    return Pipeline(Store(connect,production=True),universe,membership,not_before=control['not_before'],policy=policy)


def ingest_items(items,at=None):
    current=at or now();p=pipeline()
    result=dict(received=len(items),inserted=0,sources=0,linked=0,duplicates=0,rejected_invalid=0,rejected_date=0)
    from operation_mode import news_only
    from news_public_noise import ownership_filing_stub

    for item in items:
        if news_only() and ownership_filing_stub(item):
            result['rejected_invalid'] += 1
            continue
        pid=item.get('provider','')
        try:
            # Existing collectors already have an approved access path. Do not
            # infer a license for any new adapter from this compatibility path.
            from news_pipeline import PROVIDERS
            if pid not in PROVIDERS and pid!='scanner_yahoo':raise ValueError('unregistered_collector')
            raw={**item,'id':item.get('id') or item['url'],'excerpt':item.get('source_excerpt','')}
            if pid=='global_voices':
                raw.update(license_label='CC BY 3.0',license_url='https://creativecommons.org/licenses/by/3.0/')
            kind='official/regulatory' if pid in {'sec_edgar','federal_reserve','bls','ecb','fda','ftc','doj','eia'} else 'social/relay' if pid=='telegram_channels' else 'aggregator'
            if pid=='sec_edgar':
                match=re.search(r'https://www\.sec\.gov/Archives/edgar/data/(\d+)/',item['url'])
                if match:raw['cik']=match[1]
                raw['event_type']='regulatory'
            provider=ExistingProvider(Config(pid,'',item['publisher'],kind,True,'approved'),lambda *_: {})
            source=provider.normalize(raw,current)
            with p.store.transaction() as c:
                before=c.execute('SELECT COUNT(*) n FROM ne_events').fetchone()['n']
            eid=p.ingest(source,current)
            if eid:
                result['sources']+=1
                with p.store.transaction() as c:
                    added=c.execute('SELECT COUNT(*) n FROM ne_events').fetchone()['n']-before
                result['inserted']+=int(added>0);result['duplicates']+=int(added==0)
                project(p,eid,current)
            else:result['rejected_invalid']+=1
        except (KeyError,TypeError,ValueError):result['rejected_invalid']+=1
    return result


def project(p,eid,at):
    """Keep the original dashboard/six-hour review read model, not an AI queue."""
    record=p.store.event(eid);event=record['body'];stamp=timestamp(at)
    if record['reason'] in {'backlog_blocked','stale_or_future'}:
        return None # Audit in ne_events only; never repopulate the public feed.
    with p.store.transaction(True) as c:
        mapping=c.execute('SELECT news_id FROM ne_projection WHERE event_id=?',(eid,)).fetchone()
        held,watched=membership(c);tickers=event['tickers']
        scope='open_position' if set(tickers)&held else 'watchlist' if set(tickers)&watched else 'universe' if tickers else 'market'
        category='company' if tickers or event['event_type']!='market' else 'macro'
        first=event['sources'][0]
        facts=json.dumps({'title':event['title'],'source_excerpt':event['source_excerpt'],'canonical_event_id':eid})
        if not mapping:
            c.execute('''INSERT INTO scanner_news(fingerprint,ticker,scope,title,publisher,url,published_at,
                analysis_status,fetched_at,provider,canonical_key,original_publisher,collected_at,source_kind,
                headline_only,source_facts_json,verified_tickers_json,alternate_sources_json,content_hash,updated_at,news_category)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                ('canonical:'+eid,tickers[0] if tickers else None,scope,event['title'],first['publisher'],first['url'],
                 event['published_at'],'canonical_pending',stamp,'canonical_events',eid,first['publisher'],
                 event['collected_at'],'canonical_evidence',int(not event['source_excerpt']),facts,json.dumps(tickers),
                 json.dumps(event['provenance']),record['evidence_version'],stamp,category))
            nid=c.execute('SELECT id FROM scanner_news WHERE fingerprint=?',('canonical:'+eid,)).fetchone()['id']
            c.execute('INSERT INTO ne_projection VALUES(?,?)',(eid,nid))
        else:nid=mapping['news_id']
        analysis=c.execute("SELECT result_json FROM ne_analysis WHERE event_id=? AND version=? AND status='done'",(eid,record['evidence_version'])).fetchone()
        r=json.loads(analysis['result_json']) if analysis else {}
        c.execute('''UPDATE scanner_news SET ticker=?,verified_tickers_json=?,news_category=?,scope=?,title=?,title_he=?,summary_he=?,interpretation_he=?,sentiment=?,
            materiality=?,relevance=?,analysis_status=?,analysis_error=?,analyzed_at=?,alternate_sources_json=?,
            source_facts_json=?,content_hash=?,updated_at=? WHERE id=?''',
            (tickers[0] if tickers else None,json.dumps(tickers),category,scope,event['title'],r.get('title_he'),r.get('summary_he'),r.get('interpretation_he'),r.get('sentiment'),
             r.get('materiality'),r.get('relevance'),('public_translated' if r.get('_public_translation_only') is True else 'analyzed') if analysis else 'canonical_'+record['status'],record['reason'],
             stamp if analysis else None,json.dumps(event['provenance']),facts,record['evidence_version'],stamp,nid))
        # This is a CURRENT news projection, not the immutable canonical audit.
        # A corrected observation cannot retain an obsolete position link.
        if tickers:
            marks=','.join('?' for _ in tickers)
            c.execute(f'''DELETE FROM scanner_trade_news WHERE news_id=? AND trade_id NOT IN
                (SELECT id FROM scanner_trades WHERE ticker IN ({marks}))''',(nid,*tickers))
        else:
            c.execute('DELETE FROM scanner_trade_news WHERE news_id=?',(nid,))
        for ticker in tickers:
            for trade in c.execute("SELECT id FROM scanner_trades WHERE ticker=? AND status='open' AND is_shadow=0",(ticker,)).fetchall():
                c.execute('''INSERT INTO scanner_trade_news(trade_id,news_id,linked_at) VALUES(?,?,?)
                    ON CONFLICT(trade_id,news_id) DO NOTHING''',(trade['id'],nid,stamp))
    return nid


def completion(stage,system,payload,schema):
    from ai_provider import json_completion
    from news_call_context import checkpoint_article, call as checkpointed_call
    from .call_context import CURRENT
    usage={'final_alert_owner':True}
    context=payload.get('source',payload)
    token=CURRENT.set(dict(event_id=context['canonical_event_id'],version=context['evidence_version'],stage=stage,final_alert_owner=True))
    try:
        with checkpoint_article(context['canonical_event_id'],context['evidence_version'],
                                json.dumps(context,sort_keys=True,ensure_ascii=True)):
            value=checkpointed_call(stage,json_completion,system,payload,schema=schema,task='news',max_attempts=1,news_json_wrapping=True,structured_news=True,
                usage_task='translation' if stage.rsplit(':',1)[-1] in {'public_translation','public_translation_review'} else None,
                usage_sink=usage,repair=stage in {'editorial_repair','repair_review'} or stage.startswith(('schema_repair:','local_fallback:')))
    except Exception as exc:
        exc.canonical_usage=usage
        raise
    finally:CURRENT.reset(token)
    return value,usage


def analyze_jobs(at=None):
    from ai_routing import LocalBusy, check_available as check
    from scanner_engine import set_service_status
    from .analysis import CanonicalAnalyzer
    from .evidence import SECEvidence
    current=at or now();p=pipeline();p.recover_interrupted(current)
    with p.store.transaction() as c:
        unfinished=[r['event_id'] for r in c.execute("""SELECT e.event_id FROM ne_events e
            WHERE e.status='analyzed' AND e.reason IS NULL AND NOT EXISTS(SELECT 1 FROM ne_delivery d WHERE d.event_id=e.event_id AND d.version=e.evidence_version) LIMIT 20""")]
        rows=[dict(r) for r in c.execute("SELECT event_id FROM ne_events WHERE status='pending' ORDER BY created_at LIMIT 20")]
    recovered=0
    for eid in unfinished:
        project(p,eid,current)
        recovered+=queue_outbox(p,eid,current)
    if not rows:
        set_service_status('news_ai','idle','Canonical queue: no new due events',success=True)
        return dict(analyzed=0,alerts=recovered,errors=[])
    held,watched=membership()
    from .editorial import priority
    rows.sort(key=lambda r:priority(p.store.event(r['event_id'])['body'],held|watched))
    eid=rows[0]['event_id'];event=p.store.event(eid)['body']
    from .factual_evidence import sufficient
    if not sufficient(event):
        p.enrich(eid,[SECEvidence(os.getenv('NEWS_SEC_USER_AGENT',''))],current)
    try:
        check() # Do not claim/bill a job if the global budget/cooldown is blocked.
    except LocalBusy:
        return dict(analyzed=0,alerts=recovered,errors=[],deferred=True)
    from news_structured_envelope import output_instruction
    from .publication_review import candidates
    previous=candidates(p.store,p.store.event(eid)['body'],current)
    outcome=p.analyze(eid,CanonicalAnalyzer(completion,contract=lambda schema: ' '+output_instruction(),
                                          previous_publications=previous),current)
    if outcome=='admission_deferred':
        return dict(analyzed=0,alerts=recovered,errors=[],deferred=True)
    project(p,eid,current)
    alerts=queue_outbox(p,eid,current) if outcome=='done' else 0
    good=outcome=='done'
    set_service_status('news_ai','ok' if good else 'degraded',
        'Canonical event outcome: '+outcome,success=good)
    return dict(analyzed=int(good),alerts=alerts,errors=[] if good else [outcome])


def message(event,result,topic,tickers,*,policy=None):
    from news_pipeline import _publication_time_he
    from news_presentation import hide_relay_branding
    from news_source_links import clean_draft, append_source, safe_source_url
    from news_report_routing import report_for_presentation, REPORT_PREFIX
    report=report_for_presentation(event,result)
    from news_analyst_routing import enabled as analyst_enabled, analyst_event
    compact_analyst = (not report and topic in ('market_news','important_stock_news')
                      and analyst_enabled() and analyst_event(event))
    from news_analyst_presentation import compact_parts
    from news_copy import complementary_text
    title = hide_relay_branding(clean_draft(result['title_he']))
    summary = hide_relay_branding(clean_draft(result['summary_he']))
    from operation_mode import news_only
    if news_only():
        from news_only_editorial import analyst_subject_symbol, qualified_copy, watchlist_parts
        title, summary = qualified_copy(event.get('title'), title, summary)
    parts=[(REPORT_PREFIX if report else '📰 ')+title]
    from .engine import market_brief_event
    brief = topic == 'market_news' and policy is not None and market_brief_event(event,result,policy)
    if brief:
        parts = ['📰 עדכון שוק קצר', title]
    if tickers:parts.append('מניות: '+', '.join(tickers))
    if detail := complementary_text(title, summary):
        parts.append(detail)
    if compact_analyst:
        symbol = analyst_subject_symbol(event.get('title')) if news_only() else ', '.join(tickers)
        parts = compact_parts(title, summary, symbol)
    if topic == 'portfolio_watchlist' and news_only():
        parts = watchlist_parts(', '.join(tickers), title, summary,
                                headline_only=not event.get('source_excerpt'))
    interpretation = complementary_text(
        title, hide_relay_branding(clean_draft(result.get('interpretation_he') or '')), summary)
    if topic == 'market_news' and os.getenv('STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED','false').lower() == 'true':
        interpretation = ''
    if 0 < len(interpretation) <= 220 and not compact_analyst and not brief and not news_only():
        parts.append('משמעות אפשרית לסוחר (AI): '+interpretation)
    # Ingestion provenance stays in storage. Retain required licensed credits.
    credits=[clean_draft(s['publisher']) for s in event['sources'] if s.get('raw_metadata',{}).get('license_url')]
    footer=[]
    if credits:footer.append('\n'.join(dict.fromkeys(credits)))
    licenses={clean_draft(s.get('raw_metadata',{}).get('license_label',''))+' '+safe_source_url(s.get('raw_metadata',{}).get('license_url',''))
              for s in event['sources'] if s.get('raw_metadata',{}).get('license_url')}
    if licenses:footer.append('תרגום/תקציר AI · '+ '; '.join(sorted(licenses)))
    if topic != 'portfolio_watchlist' or not news_only():
        footer.append('פורסם: '+_publication_time_he(event['published_at']))
    from news_notice_importance import add_importance, news_importance
    from telegram_presentation import telegram_text, utf16_length
    priority = news_importance(event.get('title'), event.get('source_excerpt',''), report=report, analyst=compact_analyst)
    footer_text = '\n\n'.join(footer)
    budget = 3500 - utf16_length(telegram_text('\n\n' + footer_text, limit=100_000))
    body = ('\n'.join(parts) if topic == 'portfolio_watchlist' and news_only()
            else add_importance('\n\n'.join(parts), priority, limit=budget))
    if tickers or report or compact_analyst:
        from telegram_topics import with_stock_impact
        impact = result.get('sentiment') if (result.get('related') is True and len(tickers) == 1
                                             and not result.get('_public_translation_only')) else None
        body = with_stock_impact(body, impact)
    return append_source(body, event['sources'], required_footer=footer_text)


def general_publication_keys(event, version, topic, result=None):
    from telegram_topics import thread_id_for_event
    from .general_news import publication_keys
    kind={'market_news':'market_news','portfolio_watchlist':'position_news','important_stock_news':'stock_news'}[topic]
    from news_direction_routing import enabled, direction_for_result
    direction=direction_for_result(event,result) if enabled() and kind=='stock_news' else None
    from news_analyst_routing import enabled as analyst_enabled, analyst_event
    if result:
        from news_report_routing import delivery_type, report_for_presentation, results_only_enabled
        report=report_for_presentation(event,result)
        kind=delivery_type(kind,(result.get('title_he') or '')+'\n'+(result.get('summary_he') or ''),
                           analyst_update=analyst_event(event),company_report=report if results_only_enabled() else None)
        if report:
            kind='company_report'  # Same original-source report header as message().
    destination=[os.getenv('TELEGRAM_CHAT_ID','').strip(),thread_id_for_event(kind,stock_direction=direction)]
    return publication_keys(event,version,destination)


def queue_outbox(p,eid,at):
    from scanner_engine import enqueue_telegram
    from news_public_facts import enabled as require_facts, message_reason
    positions,watchlist=p.membership()
    count=0
    with p.store.transaction(True) as c:
        control=state(c)
        if control['mode']!='canonical':return 0
        record=c.execute('SELECT * FROM ne_events WHERE event_id=?',(eid,)).fetchone()
        if not record or record['status']!='analyzed' or record['reason']:
            return 0
        # Prior candidates can predate this atomic path. Never replay them here.
        if c.execute('SELECT 1 FROM ne_delivery WHERE event_id=? AND version=? LIMIT 1',
                     (eid,record['evidence_version'])).fetchone():
            return 0
        if not p._queue_in_transaction(c,eid,at,positions,watchlist):
            return 0
        event=json.loads(record['body_json'])
        result=c.execute("SELECT result_json FROM ne_analysis WHERE event_id=? AND version=? AND status='done'",(eid,record['evidence_version'])).fetchone()
        if not result:return 0
        result=json.loads(result['result_json'])
        for row in c.execute("SELECT * FROM ne_delivery WHERE event_id=? AND status='sandbox_pending'",(eid,)).fetchall():
            topic=row['topic'];version=row['version'];tickers=json.loads(row['tickers_json'])
            if record['reason'] or version!=record['evidence_version']:continue
            if any(c.execute('SELECT 1 FROM ne_cutover_receipts WHERE source_url=? AND topic=?',(url,topic)).fetchone() for url in event['source_urls']):
                c.execute("UPDATE ne_delivery SET status='legacy_receipt' WHERE event_id=? AND version=? AND topic=?",(eid,version,topic));continue
            key='canonical:'+eid+':'+version+':'+topic
            kind={'market_news':'market_news','portfolio_watchlist':'position_news','important_stock_news':'stock_news'}[topic]
            keys=general_publication_keys(event,version,topic,result)
            if keys:
                # Unique durable outbox keys, serialized by Store's existing
                # write transaction. Never retry an unknown/failed prior send
                # under a second event ID just because a ticker was discovered.
                if any(c.execute('SELECT 1 FROM scanner_telegram_outbox WHERE dedupe_key=?',(k,)).fetchone() for k in keys):
                    c.execute("UPDATE ne_delivery SET status='duplicate' WHERE event_id=? AND version=? AND topic=?",(eid,version,topic))
                    continue
                key=keys[0]
            body=message(event,result,topic,tickers,policy=p.policy)
            status='cancelled'
            if not (require_facts() and message_reason(event,body)):
                if enqueue_telegram(c,key,kind,body,published_at=event['published_at']):
                    c.execute('INSERT INTO ne_outbox(dedupe_key,event_id,version,topic,epoch) VALUES(?,?,?,?,?)',
                              (key,eid,version,topic,control['epoch']))
                    status='outbox'
                    count+=1
            transition=c.execute("UPDATE ne_delivery SET status=? WHERE event_id=? AND version=? AND topic=? AND status='sandbox_pending'",
                                 (status,eid,version,topic))
            if transition.rowcount!=1:
                raise RuntimeError('canonical_delivery_transition_lost')
    return count


def delivery_message(outbox):
    """Re-check epoch, identity, evidence, current membership and age at send."""
    if not active():return None
    p=pipeline()
    with p.store.transaction() as c:
        link=c.execute('SELECT * FROM ne_outbox WHERE dedupe_key=?',(outbox['dedupe_key'],)).fetchone()
        if not link or link['epoch']!=state(c)['epoch']:return None
        record=c.execute('SELECT * FROM ne_events WHERE event_id=?',(link['event_id'],)).fetchone()
        if not record or record['evidence_version']!=link['version'] or record['status']!='analyzed' or record['reason']:return None
        event=json.loads(record['body_json'])
        result=c.execute("SELECT result_json FROM ne_analysis WHERE event_id=? AND version=? AND status='done'",(link['event_id'],link['version'])).fetchone()
        if not result:return None
        result=json.loads(result['result_json']);held,watched=membership(c)
        if (outbox['dedupe_key'].startswith('canonical:general-v1:')
                and outbox['dedupe_key'] not in general_publication_keys(event,link['version'],link['topic'],result)):
            return None  # Evidence/source/destination changed since preparation.
        routes,reason=route(event,result,held,watched,p.universe,p.policy)
        matching=[tickers for topic,tickers in routes if topic==link['topic']]
        age=(now()-datetime.fromisoformat(event['published_at'])).total_seconds()
        max_age=p.policy.max_age_hours if set(event['tickers'])&(held|watched) else p.policy.market_age_hours if not event['tickers'] else p.policy.universe_age_hours
        if reason or not matching or not 0<=age<=max_age*3600:return None
        if event['published_at']<p.not_before or event['conflicts'] or any(s['rights']!='approved' for s in event['sources']):return None
        body=message(event,result,link['topic'],matching[0],policy=p.policy)
        from news_public_facts import enabled as require_facts, message_reason

        return None if require_facts() and message_reason(event,body) else body
