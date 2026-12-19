"""One pipeline per canonical event. Sandbox has NO public delivery transport."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import json
import time
import uuid
from .model import IdentityResolver, timestamp, fingerprint
from .providers import ProviderFailure
from .factual_evidence import sufficient


@dataclass(frozen=True)
class Policy:
    # Approved news-only recall defaults; runtime loads effective settings.
    personal_relevance: float=.55
    stock_relevance: float=.70
    market_relevance: float=.30
    market_low_materiality_relevance: float | None=None
    max_age_hours: int=168
    market_age_hours: int=6
    universe_age_hours: int=6
    market_briefs_enabled: bool=False


@dataclass
class Analysis:
    result:dict
    calls:list=field(default_factory=list)
    publication_duplicate:dict | None=None


def public_translation_event(event):
    import os
    from .general_news import eligible_event
    return (os.getenv('STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED','false').lower()=='true'
            and not event['tickers'] and (event['event_type']=='market' or eligible_event(event)))


def supplemental_market_event(event, result, policy):
    from news_public_importance import enabled
    return (event['event_type'] == 'market' and result['materiality'] == 'low'
            and not enabled() and policy.market_low_materiality_relevance is not None
            and result['relevance'] >= policy.market_low_materiality_relevance)


def market_brief_event(event, result, policy):
    from .market_briefs import eligible
    return (policy.market_briefs_enabled is True and not public_translation_event(event)
            and eligible(event, result) and not supplemental_market_event(event, result, policy))


def route(event,result,positions,watchlist,universe,policy):
    """Provider/trust intentionally absent from all topic decisions."""
    from news_public_importance import enabled, event_publication_check
    from news_public_noise import public_noise_reason
    from news_quality import unvetoed_public_flow

    if unvetoed_public_flow() and (reason := public_noise_reason(event)):
        return [],reason
    public_allowed,public_reason=event_publication_check(event)
    if result.get('_public_translation_only') is True:
        if public_translation_event(event):
            if not public_allowed:return [],public_reason
            return [('market_news',[])],None
        return [],'translation_scope_changed'
    if not result.get('related'):return [],'irrelevant'
    relevance=result['relevance'];materiality=result['materiality'];sentiment=result['sentiment']
    tickers=set(event['tickers'])
    if not tickers:
        from .general_news import eligible_event
        if event['event_type'] != 'market' and not eligible_event(event):
            return [],'identity_unverified'
        if not public_allowed:return [],public_reason
        if relevance<max(policy.market_relevance,.55 if enabled() else 0):return [],'below_market_threshold'
        if (materiality not in ('medium','high') and not supplemental_market_event(event, result, policy)
                and not market_brief_event(event, result, policy)):
            return [],'low_importance'
        return [('market_news',[])],None
    if relevance<policy.personal_relevance:return [],'below_relevance_threshold'
    if materiality not in ('medium','high'):return [],'low_importance'
    if sentiment not in ('positive','negative','mixed','neutral'):return [],'invalid_sentiment'
    personal=tickers&(set(positions)|set(watchlist))
    routes=[('portfolio_watchlist',sorted(personal))] if personal else []
    broad=(tickers&set(universe))-personal
    if public_allowed and broad and relevance>=max(policy.stock_relevance,.80 if enabled() else 0):
        routes.append(('important_stock_news',sorted(broad)))
    return routes,None if routes else public_reason or 'below_broad_threshold'


class Pipeline:
    def __init__(self,store,universe,membership,*,not_before,policy=None):
        self.store=store;self.universe=universe;self.identities=IdentityResolver(universe)
        self.membership=membership;self.not_before=timestamp(not_before);self.policy=policy or Policy()

    def ingest(self,source,now):
        try:
            published=datetime.fromisoformat(timestamp(source.published_at))
            age=(now-published).total_seconds()
            identities=self.identities.resolve(source)
            reason=None
            if published<datetime.fromisoformat(self.not_before):reason='backlog_blocked'
            elif age<0 or age>self.policy.max_age_hours*3600:reason='stale_or_future'
            elif not identities and source.event_type!='market':
                from .general_news import eligible_source
                if not eligible_source(source):reason='identity_unverified'
            elif source.event_type=='unknown':reason='unsupported_or_noise'
            return self.store.ingest(source,identities,reason,queued_at=now)
        except (ValueError,TypeError,KeyError):
            with self.store.transaction(True) as c:
                self.store.metric(c,'normalize','invalid_metadata',timestamp(now),provider_id=source.provider_id)
            return None

    def collect(self,providers,now):
        def one(provider):
            pid=provider.provider_id
            with self.store.transaction(True) as c:
                saved=c.execute('SELECT state_json FROM ne_provider_state WHERE provider_id=?',(pid,)).fetchone()
                state=json.loads(saved['state_json']) if saved else {}
                recovery_probe = False
                if (state.get('next_at') or '')>timestamp(now) or (state.get('lease_until') or '')>timestamp(now):return pid,state
                if state.get('terminal'):
                    # Opt-in provider-local, bounded recovery; no generic retry
                    # of unsafe/licensing/credential/invalid-metadata failures.
                    recover = getattr(type(provider), 'recover_terminal', None)
                    recovered = recover(provider, state, now) if recover else None
                    if recovered is None:return pid,state
                    state = recovered
                    recovery_probe = True
                # Short DB lease; no open transaction across provider I/O.
                state['lease_until']=timestamp(now+timedelta(minutes=5))
                c.execute('INSERT INTO ne_provider_state VALUES(?,?) ON CONFLICT(provider_id) DO UPDATE SET state_json=excluded.state_json',
                          (pid,json.dumps({**state, 'terminal': True} if recovery_probe else state)))
            started=time.monotonic()
            try:
                response=provider.fetch(state,now)
                accepted=0;invalid=0
                for raw in response['items']:
                    try: source=provider.normalize(raw,now)
                    except (ValueError,TypeError,KeyError):
                        invalid+=1
                        with self.store.transaction(True) as c:self.store.metric(c,'normalize','invalid_metadata',timestamp(now),provider_id=pid)
                        continue
                    accepted+=bool(self.ingest(source,now))
                for source_id in response.get('withdrawn_ids',[]):self.store.withdraw(pid,source_id,now)
                state={**state,'status':response.get('status','ok'),'attempts':0,'terminal':False,'error':None,
                    'http_status':None,'retry_after':0,
                    'cursor':response.get('cursor'),'page':response.get('page',0),
                    'cycle_started':response.get('cycle_started'),
                    'checkpoint_json':json.dumps(response.get('checkpoint',json.loads(state.get('checkpoint_json','{}')))),
                    'etag':response.get('etag',state.get('etag','')),
                    'last_modified':response.get('last_modified',state.get('last_modified','')),
                    'coverage':response.get('coverage'),'last_success':timestamp(now),
                    'next_at':timestamp(now+timedelta(seconds=max(60,provider.config.cadence)))}
                if response.get('errors'):state['error']='partial_provider_failure';state['status']='degraded'
                if invalid:
                    state['error']='source_metadata_invalid';state['status']='degraded'
                    if invalid==len(response['items']):
                        state['status']='requires_configuration';state['terminal']=True
                state['invalid_items']=invalid
                data={'raw_items':response.get('raw_item_count',len(response['items'])),'accepted_items':accepted}
            except Exception as exc:
                attempts=state.get('attempts',0)+1
                known=isinstance(exc,ProviderFailure)
                terminal=known and exc.terminal
                delay=max(exc.retry_after if known else 0, min(3600,60*2**min(attempts,6)))
                if attempts>=3:delay=max(delay,3600)
                state={**state,'status':'requires_configuration' if terminal else 'rate_limited' if known and exc.http_status==429 else 'degraded',
                    'attempts':attempts,'terminal':bool(terminal),'error':exc.reason if known else type(exc).__name__,
                    'http_status':exc.http_status if known else None,'retry_after':exc.retry_after if known else 0,
                    'next_at':timestamp(now+timedelta(seconds=delay))}
                data={}
            state['last_attempt']=timestamp(now);state['latency']=time.monotonic()-started;state.pop('lease_until',None)
            with self.store.transaction(True) as c:
                c.execute('INSERT INTO ne_provider_state VALUES(?,?) ON CONFLICT(provider_id) DO UPDATE SET state_json=excluded.state_json',
                          (pid,json.dumps(state)))
                self.store.metric(c,'provider',state['status'],timestamp(now),provider_id=pid,latency=state['latency'],**data)
            return pid,state
        with ThreadPoolExecutor(max_workers=3,thread_name_prefix='phase2-provider') as pool:
            return dict(pool.map(one,providers))

    def enrich(self,event_id,providers,now):
        event=self.store.event(event_id)['body']
        if event['non_publication_reason'] in ('backlog_blocked','stale_or_future','identity_unverified','unsupported_or_noise'):return False
        changed=False
        for provider in providers:
            if not provider.can_handle(event):continue
            key=provider.cache_key(event)
            job_key='evidence:'+key
            with self.store.transaction(True) as c:
                cache=c.execute('SELECT body_json FROM ne_evidence_cache WHERE cache_key=?',(key,)).fetchone()
                saved=c.execute('SELECT state_json FROM ne_provider_state WHERE provider_id=?',(job_key,)).fetchone()
                state=json.loads(saved['state_json']) if saved else {}
                if not cache:
                    if state.get('terminal') or state.get('next_at','')>timestamp(now):continue
                    state['next_at']=timestamp(now+timedelta(minutes=5))
                    c.execute('INSERT INTO ne_provider_state VALUES(?,?) ON CONFLICT(provider_id) DO UPDATE SET state_json=excluded.state_json',
                              (job_key,json.dumps(state)))
            if cache:
                from .model import Source
                source=Source(**json.loads(cache['body_json']))
            else:
                try:
                    raw=provider.fetch_evidence(event)
                    source=provider.normalize_evidence(raw,event)
                    if not provider.validate_identity(source,event):raise ValueError('evidence_identity_mismatch')
                except Exception as exc:
                    known=isinstance(exc,ProviderFailure)
                    attempts=state.get('attempts',0)+1
                    state.update(status='degraded',attempts=attempts,
                        error=exc.reason if known else type(exc).__name__,
                        terminal=exc.terminal if known else True,
                        next_at=timestamp(now+timedelta(seconds=max(exc.retry_after if known else 0,3600 if attempts>=3 else 60*2**attempts))))
                    with self.store.transaction(True) as c:
                        c.execute('UPDATE ne_provider_state SET state_json=? WHERE provider_id=?',(json.dumps(state),job_key))
                        self.store.metric(c,'enrichment','failed',timestamp(now),event_id,provider.provider_id,
                            reason=state['error'],http_status=exc.http_status if known else None)
                    continue
                with self.store.transaction(True) as c:
                    c.execute('INSERT INTO ne_evidence_cache VALUES(?,?,?) ON CONFLICT(cache_key) DO NOTHING',
                              (key,json.dumps(source.data()),timestamp(now)))
                    c.execute('UPDATE ne_provider_state SET state_json=? WHERE provider_id=?',
                              (json.dumps({'status':'ok','last_success':timestamp(now)}),job_key))
                    self.store.metric(c,'enrichment','success',timestamp(now),event_id,provider.provider_id)
            before=self.store.event(event_id)['evidence_version']
            attached=self.ingest(source,now)
            if attached!=event_id:
                raise ValueError('evidence_event_mismatch')
            changed|=before!=self.store.event(event_id)['evidence_version']
        return changed

    def analyze(self,event_id,analyzer,now):
        record=self.store.event(event_id)
        if record['status']=='analyzing':return 'running'
        if record['status'] not in ('pending','analyzed'):return record['status']
        event=record['body'];version=record['evidence_version']
        positions,watchlist=self.membership()
        age=(now-datetime.fromisoformat(event['published_at'])).total_seconds()
        maximum=self.policy.max_age_hours if set(event['tickers'])&(set(positions)|set(watchlist)) else self.policy.market_age_hours if not event['tickers'] else self.policy.universe_age_hours
        reason=None
        if age<0 or age>maximum*3600:reason='stale_or_future'
        elif not sufficient(event):reason='insufficient_information'
        elif sum(len(v['text']) for v in event['normalized_evidence'])>12000:reason='evidence_budget_exceeded' # no silent truncation
        elif any(s['rights'] not in ('approved','internal_review') for s in event['sources']):reason='license_required'
        if reason:
            with self.store.transaction(True) as c:
                c.execute('UPDATE ne_events SET status=?,reason=? WHERE event_id=?',('blocked',reason,event_id))
                self.store.metric(c,'precheck',reason,timestamp(now),event_id,ai_calls_avoided=0)
            return reason
        owner=uuid.uuid4().hex
        with self.store.transaction(True) as c:
            c.execute('''INSERT INTO ne_analysis(event_id,version,status,started_at,owner) VALUES(?,?,'running',?,?)
                ON CONFLICT(event_id,version) DO NOTHING''',(event_id,version,timestamp(now),owner))
            saved=c.execute('SELECT * FROM ne_analysis WHERE event_id=? AND version=?',(event_id,version)).fetchone()
            if saved['owner']!=owner:
                self.store.metric(c,'analysis','cached_or_already_claimed',timestamp(now),event_id,ai_calls_avoided=1)
                return saved['status']
            c.execute("UPDATE ne_events SET status='analyzing' WHERE event_id=? AND evidence_version=?",(event_id,version))
        from ai_routing import LocalBusy
        started=time.monotonic()
        try:
            # Network/LLM is strictly outside every DB transaction.
            output=analyzer(event)
            from news_quality import ANALYSIS_SCHEMA,PUBLIC_TRANSLATION_SCHEMA
            import jsonschema
            translation=output.result.get('_public_translation_only') is True
            if translation:
                if not public_translation_event(event):
                    raise ValueError('translation_scope_changed')
                jsonschema.validate({k:v for k,v in output.result.items() if k!='_public_translation_only'},PUBLIC_TRANSLATION_SCHEMA)
            else:
                jsonschema.validate(output.result,ANALYSIS_SCHEMA)
            if any(not __import__('re').search('[\u0590-\u05ff]',output.result[k]) for k in (('title_he','summary_he') if translation else ('title_he','summary_he','interpretation_he'))):
                raise ValueError('news_missing_hebrew')
            status='done';error=None
        except LocalBusy:
            with self.store.transaction(True) as c:
                released = c.execute(
                    "DELETE FROM ne_analysis WHERE event_id=? AND version=? AND owner=? AND status='running'",
                    (event_id,version,owner),
                ).rowcount
                if released == 1:
                    c.execute(
                        "UPDATE ne_events SET status='pending' WHERE event_id=? AND evidence_version=? AND status='analyzing'",
                        (event_id,version),
                    )
            return 'admission_deferred'
        except Exception as exc:
            output=Analysis({},getattr(exc,'calls',[]))
            status='failed';error=getattr(exc,'safe_reason',type(exc).__name__)
            # Fail closed; no automatic rerun of a permanent/ambiguous call.
        with self.store.transaction(True) as c:
            c.execute('UPDATE ne_analysis SET status=?,result_json=?,error=?,finished_at=?,latency=? WHERE event_id=? AND version=? AND owner=?',
                      (status,json.dumps(output.result),error,timestamp(now),time.monotonic()-started,event_id,version,owner))
            # If new facts arrived during the call, old output cannot publish.
            current=c.execute('SELECT evidence_version,reason FROM ne_events WHERE event_id=?',(event_id,)).fetchone()
            if current['evidence_version']==version and current['reason']!='source_retracted':
                publication_reason='duplicate_publication' if status=='done' and output.publication_duplicate else error
                c.execute('UPDATE ne_events SET status=?,reason=? WHERE event_id=?',('analyzed' if status=='done' else 'quality_failed',publication_reason,event_id))
                if output.publication_duplicate:
                    self.store.metric(c,'publication_review','duplicate',timestamp(now),event_id,
                                      version=version,prior=output.publication_duplicate)
            self.store.metric(c,'analysis',status,timestamp(now),event_id,providers=event['providers'],
                latency=time.monotonic()-started,calls=output.calls,invocations=1)
            if self.store.production:
                from .admin_outcome import persist
                persist(c,event_id,version,status,error,output.calls)
        return status

    def queue(self,event_id,now):
        positions,watchlist=self.membership()
        with self.store.transaction(True) as c:
            return self._queue_in_transaction(c,event_id,now,positions,watchlist)

    def _queue_in_transaction(self,c,event_id,now,positions,watchlist):
        r=c.execute('SELECT * FROM ne_events WHERE event_id=?',(event_id,)).fetchone()
        if r['status']!='analyzed':return []
        if r['reason']=='duplicate_publication':return []
        event=json.loads(r['body_json']);version=r['evidence_version']
        analyzed=c.execute("SELECT result_json FROM ne_analysis WHERE event_id=? AND version=? AND status='done'",(event_id,version)).fetchone()
        if not analyzed:return []
        age=(now-datetime.fromisoformat(event['published_at'])).total_seconds()
        personal=bool(set(event['tickers'])&(set(positions)|set(watchlist)))
        max_age=self.policy.max_age_hours if personal else self.policy.market_age_hours if not event['tickers'] else self.policy.universe_age_hours
        reason='backlog_blocked' if event['published_at']<self.not_before else 'stale_or_future' if not 0<=age<=max_age*3600 else 'source_conflict' if event['conflicts'] else 'license_required' if any(s['rights']!='approved' for s in event['sources']) else None
        routes=[]
        if not reason:routes,reason=route(event,json.loads(analyzed['result_json']),positions,watchlist,self.universe,self.policy)
        for topic,tickers in routes:
            c.execute('INSERT INTO ne_delivery VALUES(?,?,?,?,?,?) ON CONFLICT(event_id,version,topic) DO NOTHING',
                      (event_id,version,topic,json.dumps(tickers),'sandbox_pending',timestamp(now)))
        c.execute('UPDATE ne_events SET reason=? WHERE event_id=?',(reason,event_id))
        return routes

    def deliver_preview(self,event_id,now):
        """Revalidates current membership/version. Never calls Telegram."""
        self.queue(event_id,now)
        positions,watchlist=self.membership()
        previews=[]
        with self.store.transaction(True) as c:
            event_row=c.execute('SELECT * FROM ne_events WHERE event_id=?',(event_id,)).fetchone()
            event=json.loads(event_row['body_json'])
            for r in c.execute("SELECT * FROM ne_delivery WHERE event_id=? AND status='sandbox_pending'",(event_id,)).fetchall():
                allowed=not event_row['reason'] and r['version']==event_row['evidence_version']
                tickers=set(json.loads(r['tickers_json']))
                if r['topic']=='portfolio_watchlist':
                    tickers &= set(positions)|set(watchlist)
                    allowed=allowed and bool(tickers)
                if r['topic']=='important_stock_news':allowed=allowed and not bool(tickers&(set(positions)|set(watchlist)))
                c.execute('UPDATE ne_delivery SET status=? WHERE event_id=? AND version=? AND topic=?',
                          ('previewed' if allowed else 'cancelled',event_id,r['version'],r['topic']))
                if allowed:previews.append({'topic':r['topic'],'event_id':event_id,'version':r['version'],'tickers':sorted(tickers)})
        return previews

    def recover_interrupted(self,now,maximum_seconds=600):
        """Do not repeat a possibly billed request after a process crash."""
        with self.store.transaction(True) as c:
            rows=c.execute("SELECT * FROM ne_analysis WHERE status='running' AND started_at<?",
                           (timestamp(now-timedelta(seconds=maximum_seconds)),)).fetchall()
            for row in rows:
                c.execute("UPDATE ne_analysis SET status='interrupted_unknown',error='operator_review_required' WHERE event_id=? AND version=?",
                          (row['event_id'],row['version']))
                c.execute("UPDATE ne_events SET status='quality_failed',reason='interrupted_unknown' WHERE event_id=? AND evidence_version=? AND status='analyzing'",(row['event_id'],row['version']))
                if self.store.production:
                    from .admin_outcome import persist
                    persist(c,row['event_id'],row['version'],'interrupted_unknown','operator_review_required',[],now)
            return len(rows)
