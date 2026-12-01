"""Group secondary public notices using the existing durable Telegram outbox."""
import hashlib
import json
import os
import re
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo


EVENT = 'news_digest'
PENDING = 'news_digest_pending'
SENDING = 'news_digest_sending'
FLAG = 'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED'
ISRAEL = ZoneInfo('Asia/Jerusalem')
COMMENTARY_PUBLISHERS = frozenset({
    '24/7 wall st.', 'gurufocus.com', 'motley fool', 'simply wall st.', 'tikr', 'trefis', 'zacks',
})
SECONDARY = re.compile(
    r"^\s*(?:analysis|opinion|market chatter|social buzz|commentary|prediction)\s*:"
    r"|\b(?:roundup|recap|what to watch|is trending|here.s why|how to play|"
    r"stocks? to watch|outlook for (?:the )?stock|how much .{0,70}would be worth)\b"
    r"|\b(?:stock|shares)\s+(?:up|down|climbs?|slides?|gains?|falls?|rises?|jumps?|drops?|rallies|surges?)\b", re.I)
# Protect new source events even when a headline uses an editorial wrapper.
DIRECT = re.compile(
    r'\b(?:raises?|lower[se]?d?|cuts?|withdraws?|suspends?|reaffirms?)\b.{0,45}'
    r'\b(?:guidance|forecast|dividend|outlook)\b'
    r'|\b(?:acquires?|acquired|to acquire|merges?|merger agreement|takeover bid|'
    r'files? for bankruptcy|chapter 11|defaults?|data breach|cyberattack|'
    r'cuts? .{0,20}(?:jobs|workforce)|layoffs?|'
    r'FDA approval|approves?|approved|clears?|blocks?|fines?|recalls?|'
    r'(?:CEO|CFO) (?:resigns?|steps down|appointed|retires?)|'
    r'(?:contract|agreement) worth|signs? .{0,45}(?:contract|agreement)|'
    r'not supply compute .{0,40}customers)\b', re.I)
_CONFERENCE = re.compile(
    r'^\s*(?P<issuer>[A-Za-z0-9][A-Za-z0-9 &.\'-]{1,64}?)\s+'
    r'(?P<speaker>CFO|CEO|COO|President|Chief Financial Officer|Chief Executive Officer):'
    r'\s*(?P<claim>[^:\n]{5,360}?)\s+[-–—]\s+'
    r'(?P<event>[A-Z][A-Za-z0-9 &.\'-]{1,62} (?:Conference|Investor Day|Summit))'
    r'(?:\s+\$[A-Z][A-Z0-9.-]{0,11})?(?:\|FJ)?\s*\.?$', re.I)


def enabled():
    from news_quality import unvetoed_public_flow

    return os.getenv(FLAG, 'false').strip().lower() == 'true' and unvetoed_public_flow()


def style(row):
    """Return a grouping class from source evidence; unknown stays immediate."""
    from news_quality import source_facts
    from news_public_importance import source_importance
    from news_report_routing import has_reported_results
    from news_analyst_routing import is_analyst_update
    from news_topic_materiality import market_has_material_fact

    facts = source_facts(row)
    title, excerpt = facts['title'], facts['source_excerpt']
    if (has_reported_results(title, excerpt) or is_analyst_update(title, excerpt)
            or market_has_material_fact(title, excerpt) or DIRECT.search(title) or DIRECT.search(excerpt)
            or source_importance(title, excerpt)[0]):
        return None
    if row.get('provider') == 'yahoo_priority':
        publisher = str(facts['publisher'] or '').strip().casefold()
        if publisher in COMMENTARY_PUBLISHERS or SECONDARY.search(title):
            return 'hourly', ''
    if row.get('provider') == 'telegram_channels' and (m := _CONFERENCE.fullmatch(title)):
        labels = {'chief financial officer': 'cfo', 'chief executive officer': 'ceo'}
        speaker = m['speaker'].casefold()
        identity = '|'.join((m['issuer'].casefold(), labels.get(speaker, speaker), m['event'].casefold()))
        return 'conference', identity
    return None


def closed_hour(at):
    utc = at.astimezone(timezone.utc)
    return utc.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def render(group, close, articles):
    if group == 'hourly':
        start = close - timedelta(hours=1)
        window = f'{start.astimezone(ISRAEL):%H:%M}–{close.astimezone(ISRAEL):%H:%M}'
        header = '📰 סיכום חדשות שעתי · ' + window
    else:
        header = '📰 עדכונים מאותה הופעה'
    lines = [header]
    for article in articles:
        symbols = ', '.join(article['tickers'])
        lines.append('• ' + (symbols + ' · ' if symbols else '') + article['title'])
    return '\n'.join(lines)


def fits(text):
    from telegram_presentation import telegram_text, utf16_length

    # Allow the existing public footer and bidi formatting their own space.
    return utf16_length(telegram_text(text, limit=100_000)) <= 3400


def _destination(kind):
    from telegram_topics import thread_id_for_event

    thread = thread_id_for_event(kind)
    chat = os.getenv('TELEGRAM_CHAT_ID', '').strip()
    return hashlib.sha256(f'{chat}:{thread}'.encode()).hexdigest() if chat and thread else None


def _stamp(at):
    return at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def queue_or_send(cur, row, key, kind, message, now, *, title, tickers=()):
    """Choose exactly one send path, inside the caller's news write transaction."""
    from news_events.control import publication_allowed, state
    from news_only_editorial import qualified_copy
    from news_presentation import hide_relay_branding
    from news_quality import public_headline_complete
    from scanner_engine import enqueue_telegram

    grouping = style(row) if enabled() else None
    if not grouping or kind not in {'stock_news', 'market_news', 'watchlist_news'}:
        return enqueue_telegram(cur, key, kind, message, published_at=row['published_at'])
    destination = 'watchlist_news' if kind == 'watchlist_news' else 'market_news'
    binding = _destination(destination)
    if not binding:
        return enqueue_telegram(cur, key, kind, message, published_at=row['published_at'])
    mode = state(cur)
    if mode['mode'] != 'phase1' or not publication_allowed(cur,key,kind,row['published_at']):
        return False
    boundary = os.getenv('TELEGRAM_NEWS_NOT_BEFORE', '').strip()
    from news_pipeline import _parse_time
    if boundary and _parse_time(row['published_at']) < _parse_time(boundary):
        return False
    title, _ = qualified_copy(row.get('title'), title, '')
    title = ' '.join(hide_relay_branding(title).split())
    group, identity = grouping
    close = closed_hour(now)
    event_hour = (_stamp(closed_hour(_parse_time(row['published_at']))) if group=='conference' else '')
    if (not public_headline_complete(row.get('title'),title)
            or not fits(render(group,close,[{'title':title,'tickers':tickers}]))):
        return enqueue_telegram(cur,key,kind,message,published_at=row['published_at'])
    article = dict(news_id=row['id'], version=row.get('content_hash') or 'v1', title=title, tickers=list(tickers))
    if cur.execute("SELECT 1 FROM scanner_telegram_outbox WHERE dedupe_key=?",(key,)).fetchone():
        return False

    def record_member(parent):
        # This durable receipt uses the original key and cannot be claimed by
        # either sender. The aggregate row is the only actual Telegram send.
        cur.execute("INSERT INTO scanner_telegram_outbox "
                    "(dedupe_key,event_type,message,status,attempts,next_attempt_at,created_at) "
                    "VALUES(?,?,?,'news_digest_member',0,?,?)",
                    (key,kind,parent,_stamp(now),_stamp(now)))
        return True

    family = hashlib.sha256(f'{binding}|{mode["epoch"]}|{destination}|{group}|{identity}|{event_hour}|{_stamp(close)}'.encode()).hexdigest()
    prefix = f'news-digest:v1:{family}:'
    first_due = close if group == 'hourly' else now + timedelta(seconds=90)
    for _ in range(3):
        last = cur.execute("""SELECT id,dedupe_key,status,message,next_attempt_at,attempts
            FROM scanner_telegram_outbox WHERE dedupe_key LIKE ? ORDER BY id DESC LIMIT 1""",
            (prefix+'%',)).fetchone()
        if last:
            payload = json.loads(last['message'])
            if any(item['news_id']==article['news_id'] and item['version']==article['version']
                   for item in payload['articles']):
                return False
            combined = payload['articles']+[article]
            if (last['status']==PENDING and not last['attempts']
                    and _parse_time(last['next_attempt_at']) > now and fits(render(group,close,combined))):
                payload['articles'] = combined
                cur.execute("""UPDATE scanner_telegram_outbox SET message=?
                    WHERE id=? AND status=? AND attempts=0 AND message=?""",
                    (json.dumps(payload,ensure_ascii=False),last['id'],PENDING,last['message']))
                if cur.rowcount:
                    return record_member(last['dedupe_key'])
                continue
        page = int(last['dedupe_key'].rsplit(':',1)[-1])+1 if last else 1
        payload = dict(version=1, epoch=mode['epoch'], group=group, identity=identity, close=_stamp(close),
                       event_hour=event_hour, due=_stamp(first_due), destination=destination,
                       binding=binding, articles=[article])
        cur.execute("""INSERT INTO scanner_telegram_outbox
            (dedupe_key,event_type,message,status,attempts,next_attempt_at,created_at)
            VALUES(?,?,?,?,0,?,?) ON CONFLICT(dedupe_key) DO NOTHING""",
            (prefix+str(page),EVENT,json.dumps(payload,ensure_ascii=False),PENDING,_stamp(first_due),_stamp(now)))
        if cur.rowcount:
            return record_member(prefix+str(page))
    return enqueue_telegram(cur,key,kind,message,published_at=row['published_at'])


def delivery_message(conn, row, now):
    """Revalidate evidence, destination and active watch membership at send."""
    from news_events.control import state
    from news_pipeline import _parse_time
    from news_watchlist_editorial import public_watchlist_subject
    from news_quality import public_headline_complete
    from news_public_noise import public_noise_reason

    payload = json.loads(row['message'])
    mode = state(conn)
    boundary = os.getenv('TELEGRAM_NEWS_NOT_BEFORE','').strip()
    destination = payload['destination']
    due = _parse_time(payload['due'])
    if (not enabled() or row['event_type']!=EVENT or payload['version']!=1
            or destination not in {'market_news','watchlist_news'} or _destination(destination)!=payload['binding']
            or mode['mode']!='phase1' or mode['epoch']!=payload['epoch']
            or not timedelta(0) <= now-due <= timedelta(hours=2)):
        return None
    articles = payload['articles']
    retained_ids = tuple(item['news_id'] for item in articles)
    if not retained_ids:
        return None
    slots = ','.join('?' for _ in retained_ids)
    retained = {n['id']:dict(n) for n in conn.execute(f'SELECT * FROM scanner_news WHERE id IN ({slots})',retained_ids)}
    watched = {}
    if destination=='watchlist_news':
        for n in conn.execute('SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1'):
            watched[n['ticker']]=n['company']
    current = []
    for article in articles:
        n = retained.get(article['news_id'])
        if (not n or (n.get('content_hash') or 'v1')!=article['version']
                or n.get('analysis_status') not in {'analyzed','public_translated'}
                or public_noise_reason(n) or not public_headline_complete(n.get('title'),article['title'])
                or style(n)!=(payload['group'],payload['identity'])
                or (mode['not_before'] and _parse_time(n['published_at'])<_parse_time(mode['not_before']))
                or (boundary and _parse_time(n['published_at'])<_parse_time(boundary))):
            continue
        if payload['group']=='conference' and _stamp(closed_hour(_parse_time(n['published_at'])))!=payload['event_hour']:
            continue
        if destination=='watchlist_news':
            tickers = [t for t in article['tickers'] if t in watched and public_watchlist_subject(n,t,watched[t])[0]]
            if not tickers:
                continue
            article = {**article,'tickers':tickers}
        current.append(article)
    if not current:
        return None
    text = render(payload['group'],_parse_time(payload['close']),current)
    return (destination,text) if fits(text) else None


def deliver(row, cfg, now, send):
    """Retry a confirmed rate-limit response; never blindly repeat a send."""
    from database import get_db_connection

    with get_db_connection() as conn:
        try:
            content = delivery_message(conn,row,now) if cfg.get('telegram_enabled') else None
        except (ValueError,TypeError,KeyError,AttributeError):
            content = None
    status, error, next_due = 'cancelled', 'news_digest_no_current_articles_or_route', row['next_attempt_at']
    if content:
        destination, text = content
        result = send(text,cfg,destination,analyst_update=False,company_report=False,require_receipt=True)
        if result == 'sent':
            status, error = 'sent', None
        else:
            status, error = 'failed', 'news_digest_delivery_failed_or_unverified'
            try:
                failure = json.loads(result)
                if (isinstance(failure,dict) and failure.get('http_status')==429 and not failure.get('terminal')
                        and row['attempts']<5):
                    wait = float(failure.get('retry_after') or 0)
                    if 0 <= wait <= 3600:
                        status, error = PENDING, 'news_digest_rate_limited'
                        next_due = _stamp(now + timedelta(seconds=max(30,wait)))
            except (ValueError,TypeError,OverflowError):
                pass
    with get_db_connection() as conn:
        conn.execute("""UPDATE scanner_telegram_outbox
            SET status=?,attempts=attempts+?,next_attempt_at=?,sent_at=?,last_error=?
            WHERE id=? AND status=? AND next_attempt_at=?""",
            (status,int(bool(content)),next_due,_stamp(now) if status=='sent' else None,error,
             row['id'],SENDING,row['next_attempt_at']))
    return status
