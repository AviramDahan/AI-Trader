"""Private phase-one quality telemetry. One incident, no model or delivery calls."""
import json
import os
from datetime import datetime, timedelta, timezone

KEY = 'news_delivery_quality_v1'
MINUTES = 10
LABELS = {
    'silent': 'קליטה ללא פרסומים',
    'general_silent': 'החדשות הכלליות אינן נמסרות למרות פעילות בנושאים אחרים',
    'watch': 'אירועי מעקב ללא מסירה',
    'queue': 'תור חדשות מתיישן',
    'sources': 'מקורות שאינם מתעדכנים',
    'sec': 'מעקב SEC נעצר',
    'unclear': 'שיעור גבוה של השפעות לא ברורות',
    'copies': 'טקסט זהה במסירות נפרדות',
    'short': 'כותרות חשודות כקטועות',
    'missed': 'אירועים מהותיים ללא מסירה',
}


def _age(now, stamp):
    try:
        return (now - datetime.fromisoformat(stamp.replace('Z', '+00:00'))).total_seconds()
    except (AttributeError, TypeError, ValueError):
        return None


def _recent(now, stamp, seconds):
    age = _age(now, stamp)
    return age is not None and 0 <= age < seconds


def _fallback_ready(conn, now):
    """Use the existing cost ledger, never probe or enable paid inference."""
    from ai_routing import enabled, openrouter_fallback_enabled

    if not (enabled() and openrouter_fallback_enabled()):
        return False
    from ai_provider import configured_model

    analysis_model, translation_model = (configured_model(task) for task in ('news','translation'))
    analysis_model = analysis_model if analysis_model and not analysis_model.startswith('ollama/') else None
    translation_model = translation_model if translation_model and not translation_model.startswith('ollama/') else None
    if not (analysis_model or translation_model):
        return False
    start = (now - timedelta(minutes=15)).strftime('%Y-%m-%dT%H:%M:%S')
    end = (now + timedelta(seconds=1)).strftime('%Y-%m-%dT%H:%M:%S')
    latest = conn.execute("""SELECT timestamp,success,generation_id FROM ai_call_usage
        WHERE ((parent_task='news_analysis' AND model=?)
            OR (parent_task='news_translation' AND model=?))
        AND timestamp>=? AND timestamp<? ORDER BY timestamp DESC,call_id DESC LIMIT 1""",
        (analysis_model, translation_model, start, end)).fetchone()
    # Require an observed validated provider completion. Unknown or failed
    # latest usage is not a positive readiness signal.
    if not latest or latest['success'] != 1 or not _recent(now, latest['timestamp'], 900):
        return False
    generation = latest['generation_id']
    return bool(isinstance(generation, str) and generation and not generation.startswith('ollama:'))


def _general_candidate(row, watched, now):
    """Count only evidenced, recent sources actually eligible for General."""
    from news_publication_gate import decide, covers_general_stock
    from news_hourly_digest import _route
    from news_pipeline import _loads, watchlist_issuer_tickers, _int_env

    row = dict(row)
    max_age = min(6, _int_env('STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS',6,1,24))*3600
    if (row['scope'] not in {'market','universe'} or row.get('duplicate_of')
            or row.get('signal_id') or row['analysis_status'] == 'stale_skipped'
            or not _recent(now, row['published_at'], max_age)):
        return False
    # An issuer being watched, or an unavailable/malformed mapping, should
    # not inflate the expected-supply count for general news.
    kind = 'market_news' if row['scope']=='market' else 'stock_news'
    if kind=='market_news' and _loads(row.get('verified_tickers_json'), []):
        return False
    if kind=='stock_news':
        if not covers_general_stock(row):
            return False
        symbols = _loads(row.get('verified_tickers_json'), [])
        if not isinstance(symbols, list) or not symbols or any(not isinstance(t,str) for t in symbols):
            return False
        if any(member in watched for ticker in symbols for member in
               watchlist_issuer_tickers(ticker,title=row['title'])):
            return False
    verdict = decide(row,kind)
    return verdict.disposition in {'direct','digest'} and _route(row,kind,row['title'])=='market_news'


def _direct_delivery_topic(notice, sources):
    """Resolve known direct reroutes using the retained exact news version.

    Legacy broad rows do not persist their resolved Telegram destination.
    Unknown or changed source provenance stays unknown, never proof of General
    silence. Digests store a separate explicit destination in their payload.
    """
    kind = notice['event_type']
    if kind not in {'market_news','stock_news'}:
        return kind
    from news_analyst_routing import enabled as analyst_enabled, is_analyst_update
    from news_report_routing import results_only_enabled, is_company_report, delivery_type
    from news_macro_routing import enabled as macro_enabled, is_macro_story
    from news_direction_routing import enabled as directional_enabled
    from news_quality import source_facts

    parts = notice['dedupe_key'].split(':')
    if (len(parts) != (3 if kind=='market_news' else 4)
            or parts[0] != ('market-news' if kind=='market_news' else 'stock-news')
            or not parts[1].isdigit()):
        return None
    source = sources.get(parts[1])
    if (not source or (source.get('content_hash') or 'v1') != parts[2]
            or source.get('duplicate_of') or source.get('analysis_error')
            or source.get('analysis_status') not in {'analyzed','public_translated'}):
        return None
    facts = source_facts(source)
    analyst = is_analyst_update(facts['title'],facts['source_excerpt']) if analyst_enabled() else None
    report = (is_company_report(facts['title'],facts['source_excerpt'])
              and is_company_report(notice['message'])) if results_only_enabled() else None
    if (kind=='stock_news' and directional_enabled() and source.get('quality_version') in (2,3)
            and source.get('analysis_status')=='analyzed' and not (analyst or report)):
        return None  # Directional routing depends on the reviewed result.
    if not (analyst or report) and macro_enabled() and is_macro_story(source):
        kind = 'macro_news'
    return delivery_type(kind,notice['message'],analyst_update=analyst,company_report=report)


def _metrics(conn, now):
    from news_source_signals import incident, issuer_action
    from news_pipeline import _headline_verifies_ticker, watchlist_issuer_tickers
    from news_events.control import state
    from news_publication_gate import enabled as gate_enabled
    from telegram_topics import thread_id_for_event

    start = (now - timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M:%S')
    end = now.strftime('%Y-%m-%dT%H:%M:%S')
    local = conn.execute('SELECT value_json FROM scanner_settings WHERE key=?',
                         ('ollama_connectivity_watch_v1',)).fetchone()
    relay = json.loads(local['value_json']) if local else {}
    local_ready = relay.get('status') == 'ready' and _recent(now, relay.get('last_check_at'), 900)
    ready = local_ready or _fallback_ready(conn, now)
    rows = conn.execute("""SELECT n.id,n.title,n.scope,n.ticker,n.published_at,n.fetched_at,
        n.analysis_status,n.provider,n.source_kind,n.source_facts_json,n.original_publisher,
        n.publisher,n.url,n.signal_id,n.verified_tickers_json,n.quality_version,n.duplicate_of,
        n.canonical_key,n.content_hash,n.analysis_error,j.status AS job_status,j.last_error FROM scanner_news n
        LEFT JOIN scanner_news_jobs j ON n.id=j.news_id
        WHERE n.fetched_at>=? AND n.fetched_at<? AND n.scope IN ('market','watchlist','universe')
        ORDER BY n.id DESC LIMIT 1001""", (start, end)).fetchall()
    notices = conn.execute("""SELECT event_type,message,dedupe_key FROM scanner_telegram_outbox
        WHERE status='sent' AND sent_at>=? AND sent_at<? AND event_type IN
        ('news_digest','market_news','macro_news','watchlist_news','stock_news','analyst_update','company_report')
        ORDER BY id DESC LIMIT 401""", (start, end)).fetchall()
    watched = {r['ticker']: r['company'] for r in conn.execute(
        'SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1 LIMIT 100')}
    m = dict(received=len(rows), sent=len(notices), watch=0, missed=0, aged=0, sources=0,
             unclear=0, scored=0, copies=0, short=0, sec=False, ready=ready,
             bounded=len(rows) <= 1000 and len(notices) <= 400, phase1=state(conn)['mode']=='phase1')
    m['destinations'] = {}
    market_thread = thread_id_for_event('market_news')
    m['general_enabled'] = bool(market_thread and gate_enabled())
    m['general_sent'] = 0
    m['general_delivery_unknown'] = 0
    m['general_candidates'] = 0
    general_candidates = set()
    sources = {str(row['id']):dict(row) for row in rows}
    # A post sent during the observation window might have been collected
    # earlier. Resolve those direct notices in one bounded exact-ID read.
    missing = set()
    for raw_notice in notices:
        if raw_notice['event_type'] not in {'market_news','stock_news'}:
            continue
        parts = raw_notice['dedupe_key'].split(':')
        if (len(parts) in (3,4) and parts[1].isdigit() and 0 < len(parts[1]) <= 18
                and parts[1] not in sources):
            missing.add(int(parts[1]))
    if missing:
        slots = ','.join('?' for _ in missing)
        sources.update((str(n['id']),dict(n)) for n in conn.execute(
            f'SELECT id,title,content_hash,source_facts_json,provider,analysis_status,quality_version,'
            f'duplicate_of,analysis_error FROM scanner_news WHERE id IN ({slots})',tuple(sorted(missing))))
    delivered, copies = set(), set()
    for raw_notice in notices:
        notice = dict(raw_notice)
        if notice['event_type'] == 'news_digest':
            try:
                page = json.loads(notice['message'])
                if not isinstance(page,dict):
                    page = {}
            except (TypeError,ValueError):
                page = {}
            topic = page.get('destination')
            if topic not in {'market_news','macro_news','watchlist_news','stock_news',
                             'analyst_update','company_report','buyback_activity'}:
                topic = None
        else:
            page = {}
            topic = _direct_delivery_topic(notice,sources)
        if topic is None:
            m['general_delivery_unknown'] += 1
        if topic in {'market_news','macro_news','watchlist_news','stock_news','analyst_update','company_report'}:
            m['destinations'][topic] = m['destinations'].get(topic, 0) + 1
        if topic=='market_news' or (topic=='stock_news' and market_thread
                                    and thread_id_for_event('stock_news')==market_thread):
            m['general_sent'] += 1
        if notice['event_type'] != 'news_digest':
            key = notice['dedupe_key'].split(':')
            if len(key) > 1 and key[0] in {'market-news','stock-news','watchlist-news'}:
                delivered.add(key[1])
            continue
        for item in page.get('published_articles', []):
            delivered.add(str(item['news_id']))
            copy = ' '.join(str(item.get('published_copy', '')).split())
            if len(copy) >= 30:
                m['copies'] += int(copy in copies)
                copies.add(copy)
            if copy.endswith(('…', '...', ' -', ' עם', ' של', ' את', ' ב־')):
                m['short'] += 1
            if 'display_stock_impact' in item:
                m['scored'] += 1
                m['unclear'] += int(item['display_stock_impact'] not in {'positive','negative','mixed','neutral'})
    for row in rows:
        if _recent(now, row['fetched_at'], 1800) or str(row['id']) in delivered:
            continue
        if (m['general_enabled'] and m['ready'] and m['bounded'] and m['phase1']
                and m['general_candidates'] < 10 and _general_candidate(row, watched, now)):
            # Avoid amplifying source repeats, and stop expensive eligibility
            # checks after the conservative threshold has already been reached.
            general_candidates.add(' '.join(row['title'].casefold().split()))
            m['general_candidates'] = len(general_candidates)
        if row['job_status'] in {'pending', 'retry'}:
            m['aged'] += 1
        if (not str(row['last_error']).startswith(('publication_gate_hold:', 'publication_gate_review:'))
                or not _recent(now, row['published_at'], 6*3600)):
            continue
        if incident(row['title']):
            m['missed'] += 1
        if row['scope'] == 'watchlist' and row['ticker']:
            issuers = watchlist_issuer_tickers(row['ticker'], title=row['title'])
            if any(issuer_action(row['title'], lambda text: _headline_verifies_ticker(
                    symbol, watched[symbol], text, watchlist=True)) for symbol in issuers if symbol in watched):
                m['watch'] += 1
    for source in conn.execute("""SELECT cadence_seconds,last_success_at,last_attempt_at,consecutive_failures
            FROM scanner_news_providers WHERE status NOT IN ('disabled','retired') LIMIT 64"""):
        limit = max(1800, 4 * int(source['cadence_seconds'] or 0))
        age = _age(now, source['last_attempt_at'])
        if age is not None and (age > limit or (source['consecutive_failures'] >= 4
                and not _recent(now, source['last_success_at'], limit))):
            m['sources'] += 1
    from sec_intelligence import mode, killed
    if mode() in {'shadow','paper'} and not killed():
        latest = conn.execute('SELECT MAX(last_checked_at) AS stamp FROM si_checkpoints').fetchone()
        m['sec'] = bool(latest['stamp'] and not _recent(now, latest['stamp'], 3600))
        m['sec_empty'] = not bool(latest['stamp'])
    return m


def advance(previous, m, now, market_open):
    consecutive = _recent(now, previous.get('at'), 20 * 60)
    flags = set()
    empty_since = None
    if m.get('sec_empty'):
        # A new installation needs time to discover its first issuer. Only
        # count consecutive, persisted observations with the SEC lane enabled.
        empty_since = previous.get('sec_empty_since') if consecutive else None
        age = _age(now, empty_since)
        if age is None or age < 0:
            empty_since, age = now.isoformat(), 0
        if age >= 3600:
            flags.add('sec')
    if m['sources']:
        flags.add('sources')
    if m['sec']:
        flags.add('sec')
    if m['copies'] >= 2:
        flags.add('copies')
    if m['short'] >= 3:
        flags.add('short')
    if m['scored'] >= 12 and 5*m['unclear'] >= 4*m['scored']:
        flags.add('unclear')
    if m['ready'] and m['bounded'] and m['phase1']:
        if market_open and m['received'] >= 100 and m['sent'] == 0:
            flags.add('silent')
        # Specialist successes may hide a General-topic outage. Require
        # at least 10 distinct, source-eligible items older than 30 minutes
        # and a configured general lane; pure analyst or macro supply is
        # not evidence that General ought to have posted anything.
        if (market_open and m.get('general_enabled') and m.get('general_candidates', 0) >= 10
                and m['sent'] > 0 and m.get('general_sent') == 0
                and m.get('general_delivery_unknown', 0) == 0):
            flags.add('general_silent')
        if m['aged'] >= 10:
            flags.add('queue')
        if m['missed'] >= 2:
            flags.add('missed')
        if market_open and m['watch'] >= 2:
            flags.add('watch')
    streaks = {flag: min(3, 1 + (previous.get('streaks', {}).get(flag, 0) if consecutive else 0))
               for flag in sorted(flags)}
    confirmed = [flag for flag, count in streaks.items() if count >= 3]
    clear = 0 if flags else min(2, 1 + (previous.get('clear', 0) if consecutive else 0))
    # New, independent failures must not disappear behind an unresolved outage.
    reported = set(previous.get('reported', ())) if clear < 2 else set()
    alert = confirmed if set(confirmed) - reported else []
    reported.update(confirmed)
    return dict(at=now.isoformat(), metrics=m, streaks=streaks, clear=clear,
                active=bool(reported), reported=sorted(reported), sec_empty_since=empty_since), alert


def check(now=None):
    from operation_mode import news_only
    if (os.getenv('AI_TRADER_CLOUD') != 'true' or os.getenv('AI_TRADER_ROLE') != 'telegram'
            or not news_only() or os.getenv('STOCK_SCANNER_NEWS_FEED_ENABLED','true').lower() != 'true'):
        return
    from database import get_db_connection, using_postgres
    from scanner_engine import market_session_state
    from ai_operations import _enqueue
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('quality_timestamp_requires_timezone')
    now = now.astimezone(timezone.utc)
    with get_db_connection() as conn:
        row = conn.execute('SELECT updated_at FROM scanner_settings WHERE key=?', (KEY,)).fetchone()
        if row and _recent(now, row['updated_at'], MINUTES*60):
            return
        if using_postgres():
            conn.execute("SET LOCAL statement_timeout='5s'")
            conn.execute("SET LOCAL lock_timeout='2s'")
        m = _metrics(conn, now)
        if not using_postgres():
            conn.execute('BEGIN IMMEDIATE')
        conn.execute("""INSERT INTO scanner_settings(key,value_json,updated_at) VALUES(?,?,?)
                        ON CONFLICT(key) DO NOTHING""", (KEY, '{}', now.isoformat()))
        row = conn.execute('SELECT value_json FROM scanner_settings WHERE key=?' +
                           (' FOR UPDATE' if using_postgres() else ''), (KEY,)).fetchone()
        previous = json.loads(row['value_json'])
        if _recent(now, previous.get('at'), MINUTES*60):
            return
        updated, flags = advance(previous, m, now, market_session_state(now)['is_open'])
        conn.execute('UPDATE scanner_settings SET value_json=?,updated_at=? WHERE key=?',
                     (json.dumps(updated), now.isoformat(), KEY))
        if flags:
            message = ('AI-Trader Admin\nחריגה מתמשכת בחדשות · ' + ' · '.join(LABELS[key] for key in flags)
                       + f"\nבשעתיים האחרונות נקלטו {m['received']} פריטים ונשלחו {m['sent']} הודעות חדשות.")
            _enqueue(conn, 'news-quality:' + now.isoformat(), message, now.isoformat())
    return updated
