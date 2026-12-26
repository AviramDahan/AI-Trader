"""Private phase-one quality telemetry. One incident, no model or delivery calls."""
import json
import os
from datetime import datetime, timedelta, timezone

KEY = 'news_delivery_quality_v1'
MINUTES = 10
LABELS = {
    'silent': 'קליטה ללא פרסומים',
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
    model = os.getenv('OPENROUTER_NEWS_MODEL') or os.getenv('OPENROUTER_MODEL')
    if not model or model.startswith('ollama/'):
        return False
    start = (now - timedelta(minutes=15)).strftime('%Y-%m-%dT%H:%M:%S')
    end = (now + timedelta(seconds=1)).strftime('%Y-%m-%dT%H:%M:%S')
    latest = conn.execute("""SELECT timestamp,success,generation_id FROM ai_call_usage
        WHERE parent_task IN ('news_translation','news_analysis') AND model=?
        AND timestamp>=? AND timestamp<? ORDER BY timestamp DESC,call_id DESC LIMIT 1""",
        (model, start, end)).fetchone()
    # Require an observed validated provider completion. Unknown or failed
    # latest usage is not a positive readiness signal.
    if not latest or latest['success'] != 1 or not _recent(now, latest['timestamp'], 900):
        return False
    generation = latest['generation_id']
    return bool(isinstance(generation, str) and generation and not generation.startswith('ollama:'))


def _metrics(conn, now):
    from news_source_signals import incident, issuer_action
    from news_pipeline import _headline_verifies_ticker, watchlist_issuer_tickers
    from news_events.control import state

    start = (now - timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M:%S')
    end = now.strftime('%Y-%m-%dT%H:%M:%S')
    local = conn.execute('SELECT value_json FROM scanner_settings WHERE key=?',
                         ('ollama_connectivity_watch_v1',)).fetchone()
    relay = json.loads(local['value_json']) if local else {}
    local_ready = relay.get('status') == 'ready' and _recent(now, relay.get('last_check_at'), 900)
    ready = local_ready or _fallback_ready(conn, now)
    rows = conn.execute("""SELECT n.id,n.title,n.scope,n.ticker,n.published_at,n.fetched_at,
        n.analysis_status,j.status AS job_status,j.last_error FROM scanner_news n
        LEFT JOIN scanner_news_jobs j ON n.id=j.news_id
        WHERE n.fetched_at>=? AND n.fetched_at<? AND n.scope IN ('market','watchlist','universe')
        ORDER BY n.id DESC LIMIT 1001""", (start, end)).fetchall()
    notices = conn.execute("""SELECT event_type,message,dedupe_key FROM scanner_telegram_outbox
        WHERE status='sent' AND sent_at>=? AND sent_at<? AND event_type IN
        ('news_digest','market_news','watchlist_news','stock_news','analyst_update','company_report')
        ORDER BY id DESC LIMIT 401""", (start, end)).fetchall()
    watched = {r['ticker']: r['company'] for r in conn.execute(
        'SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1 LIMIT 100')}
    m = dict(received=len(rows), sent=len(notices), watch=0, missed=0, aged=0, sources=0,
             unclear=0, scored=0, copies=0, short=0, sec=False, ready=ready,
             bounded=len(rows) <= 1000 and len(notices) <= 400, phase1=state(conn)['mode']=='phase1')
    m['destinations'] = {}
    delivered, copies = set(), set()
    for notice in notices:
        page = json.loads(notice['message']) if notice['event_type'] == 'news_digest' else {}
        topic = page.get('destination') or notice['event_type']
        if topic in {'market_news','macro_news','watchlist_news','stock_news','analyst_update','company_report'}:
            m['destinations'][topic] = m['destinations'].get(topic, 0) + 1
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
