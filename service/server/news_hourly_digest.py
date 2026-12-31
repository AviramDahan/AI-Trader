"""Group secondary public notices using the existing durable Telegram outbox."""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import NamedTuple
from zoneinfo import ZoneInfo

from news_bid_headlines import Bid, bid, same_raise
from news_central_bank_briefing import Projection, briefing_key, briefing_label, distinct_members, projection
from news_publication_review import ReleaseComparison, release_comparison


EVENT = 'news_digest'
PENDING = 'news_digest_pending'
SENDING = 'news_digest_sending'
FLAG = 'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED'
YAHOO_ONLY_FLAG = 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED'
SINGLE_POSTS_FLAG = 'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED'
YAHOO_PROVIDERS = frozenset({'yahoo_priority', 'scanner_yahoo'})
NEWS_KEYS = {'market_news': 'market-news', 'stock_news': 'stock-news',
             'watchlist_news': 'watchlist-news', 'position_news': 'news'}
GATE_IDENTITY_PREFIX = 'publication-gate:'
BRIEFING_WAIT = timedelta(minutes=18)
DESTINATIONS = frozenset({'market_news', 'macro_news', 'watchlist_news', 'analyst_update', 'company_report', 'buyback_activity'})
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
    r'(?P<event>[A-Z][A-Za-z0-9 &.\'-]{1,62} (?:Conference|Investor Day|Summit|Briefing|Earnings Call))'
    r'(?:\s+\$[A-Z][A-Z0-9.-]{0,11})?(?:\|FJ)?\s*\.?$', re.I)


def enabled():
    from news_quality import unvetoed_public_flow

    return os.getenv(FLAG, 'false').strip().lower() == 'true' and unvetoed_public_flow()


def yahoo_only():
    from operation_mode import news_only

    return os.getenv(YAHOO_ONLY_FLAG, 'false').strip().lower() == 'true' and news_only()


def single_posts_enabled():
    from operation_mode import news_only

    return news_only() and os.getenv(SINGLE_POSTS_FLAG, 'true').strip().lower() == 'true'


def _required(row):
    return yahoo_only() and row.get('provider') in YAHOO_PROVIDERS


def style(row):
    """Return a grouping class from source evidence; unknown stays immediate."""
    if _required(row):
        return 'hourly', ''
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
    if m := _CONFERENCE.fullmatch(title):
        labels = {'chief financial officer': 'cfo', 'chief executive officer': 'ceo'}
        speaker = m['speaker'].casefold()
        identity = '|'.join((m['issuer'].casefold(), labels.get(speaker, speaker), m['event'].casefold()))
        return 'conference', identity
    return None


def closed_hour(at):
    utc = at.astimezone(timezone.utc)
    return utc.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def _impact_article(n, article, destination, increment, company):
    from news_direction_routing import _tickers
    from news_pipeline import _loads
    from news_quality import unvetoed_public_flow
    from news_stock_display import display_impact

    shown = _tickers(article['tickers'])
    verified = _tickers(_loads(n.get('verified_tickers_json'), []))
    analyzed = n['analysis_status'] == 'analyzed'
    sentiment = n.get('sentiment') if len(shown) == 1 and shown <= verified and analyzed else None
    if (analyzed and not increment and destination == 'analyst_update' and len(verified) > 1
            and shown <= verified and unvetoed_public_flow() and n.get('scope') in ('universe','watchlist')
            and n.get('sentiment') in (None, 'unclear')):
        from news_analyst_presentation import named_analyst_change, rated_stock
        original = n.get('title') or ''
        if rated_stock(original) and (named := named_analyst_change(original)):
            return {**article, 'display_stock_impact': named[0], 'impact_subject': named[1],
                    'tickers': article['tickers'] if len(shown) == 1 else []}
    if analyzed and not increment and shown == verified and n.get('sentiment') in (None, 'unclear'):
        if len(shown) == 1:
            sentiment = display_impact({**n, 'company': company,
                                        '_impact_review': article.get('impact_review')}, shown, sentiment)
        elif (len(shown) >= 2 and destination == 'analyst_update' and unvetoed_public_flow()
              and n.get('scope') in ('universe', 'watchlist')):
            from news_analyst_presentation import named_analyst_change, source_target
            original = n.get('title') or ''
            named = named_analyst_change(original) if len(shown) == 2 or source_target(original) else None
            if named:
                return {**article, 'display_stock_impact': named[0], 'impact_subject': named[1],
                        'tickers': [] if source_target(original) else article['tickers']}
    return {**article, 'display_stock_impact': sentiment}


def _render_article_impact(text, article):
    if 'display_stock_impact' not in article:
        return text
    from telegram_topics import with_stock_impact

    return with_stock_impact(text, article['display_stock_impact'], subject=article.get('impact_subject'))


def render(group, close, articles, *, compact=False, single=False):
    if single:
        article, = articles
        symbols = ', '.join(article['tickers'])
        return _render_article_impact('📰 ' + (symbols + ' · ' if symbols else '') + article['title'], article)
    if group == 'hourly':
        start = close - timedelta(hours=1)
        window = f'{start.astimezone(ISRAEL):%H:%M}–{close.astimezone(ISRAEL):%H:%M}'
        header = '📰 סיכום חדשות שעתי · ' + window
    elif group == 'briefing':
        header = '📰 עדכוני תדרוך · ' + briefing_label(articles[0]['briefing_bank'])
    else:
        header = '📰 עדכונים מאותה הופעה'
    lines = [header]
    for article in articles:
        symbols = ', '.join(article['tickers'])
        update_separator = ' · עדכון · ' if compact else '\n  עדכון · '
        updates = ''.join(update_separator + update for update in article.get('updates', ()))
        title = article['title']
        if group == 'briefing':
            # Repeat neither the heading nor a bare bank attribution. Leave
            # speaker names, roles, qualifiers and all reported facts intact.
            bank = briefing_label(articles[0]['briefing_bank'])
            label = re.match(rf'^\s*{re.escape(bank)}\s*[:：–—]\s*(?=\S)', title)
            if label:
                title = title[label.end():]
        lines.append(_render_article_impact('• ' + (symbols + ' · ' if symbols else '') + title + updates, article))
    return ('\n\n' if group == 'hourly' else '\n').join(lines)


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


def _route(row, kind, title):
    if _required(row):
        from news_event_selection import authorized_buyback, buyback_issuer
        original = row.get('title') or ''
        if kind in ('stock_news', 'market_news') and (buyback_issuer(original) or authorized_buyback(original)):
            return 'buyback_activity'
        from news_analyst_routing import BROAD_TYPES, enabled as analyst_enabled, is_analyst_update
        from news_quality import source_facts
        from news_report_routing import is_company_report

        facts = source_facts(row)
        if is_company_report(facts['title'], facts['source_excerpt']) and is_company_report(title):
            return 'company_report'
        if kind in BROAD_TYPES and analyst_enabled() and is_analyst_update(facts['title'], facts['source_excerpt']):
            return 'analyst_update'
    from news_macro_routing import enabled as macro_enabled, is_macro_story
    if kind in {'market_news', 'stock_news'} and macro_enabled() and is_macro_story(row):
        return 'macro_news'
    return 'watchlist_news' if kind in {'watchlist_news', 'position_news'} else 'market_news'


def _market_headline_tickers(cur, row, tickers, *, companies=None):
    from news_pipeline import _company_for_ticker, _notification_subject

    names = companies if companies is not None else {}
    from news_issuer_tokens import display_names

    names.update((ticker, _company_for_ticker(cur, ticker)) for ticker in tickers)
    display_names(names)
    # Two independent dividend predicates, not a passing comparison or a
    # watchlist match. Never expand the set admitted by the upstream checks.
    pair = re.fullmatch(
        r"([\w&. -]{2,50}?) (?:just )?(?:raised|cut|increased|reduced) its dividend "
        r"(?:by )?\d+(?:\.\d+)?%(?: this year)?,? (?:while|but|whereas) "
        r"([\w&. -]{2,50}?) (?:still )?(?:(?:raised|cut|increased|reduced) its (?:payout|dividend) "
        r"(?:by )?(?:less than |more than )?\d+(?:\.\d+)?%|offers (?:retirees |investors )?"
        r"a (?:bigger|higher|lower|smaller) (?:dividend )?yield)\.?", row.get('title') or '', re.I)
    if pair:
        from news_pipeline import _headline_verifies_ticker

        def candidates(subject):
            short = re.fullmatch(r'[A-Z][a-zA-Z]{4,31}', subject)
            return [t for t in tickers if _headline_verifies_ticker(t, names[t] or '', subject)
                    or (short and subject.casefold() not in {'group', 'holdings', 'company', 'brands', 'international'}
                        and subject.casefold() in re.findall(r'[a-z]+', (names[t] or '').casefold()))]

        first, second = map(candidates, pair.groups())
        if len(first) == len(second) == 1 and first != second:
            return first + second
    return [ticker for ticker in tickers
            if _notification_subject(row, ticker, names[ticker],
                                     watchlist=True, allow_question=True)]


def queue_or_send(cur, row, key, kind, message, now, *, title, detail='', tickers=(), claimed_id=None):
    """Choose exactly one send path, inside the caller's news write transaction."""
    from news_events.control import publication_allowed, state
    from news_only_editorial import qualified_copy
    from news_presentation import hide_relay_branding
    from news_quality import public_headline_complete
    from news_public_facts import enabled as require_facts, message_reason
    from scanner_engine import enqueue_telegram
    from news_publication_gate import VERSION, publication_decision
    from news_pipeline import _published_time

    required = _required(row)
    from news_target_pairs import conflicting_prior
    if kind in ('stock_news', 'market_news', 'analyst_update') and conflicting_prior(cur, row):
        return False
    decision = publication_decision(cur, row, kind, tickers)
    if decision is not None:
        from news_copy_evidence import unattributed_valuation
        from news_source_signals import estimated_amounts_supported
        from news_quality import source_facts
        facts = source_facts(row)
        shown = str(title or '') + '\n' + str(detail or '')
        if unattributed_valuation(facts['title'] + ' ' + facts['source_excerpt'], shown):
            return False
        if not estimated_amounts_supported(facts['title'], facts['source_excerpt'], shown):
            return False
    if decision is not None and decision.reason == 'confirmed_urgent_issuer_release':
        required = False
    gated_digest = decision is not None and decision.disposition == 'digest'
    if decision is not None and decision.disposition in {'hold', 'review'}:
        if row.get('job_id') is not None:
            cur.execute('UPDATE scanner_news_jobs SET last_error=? WHERE id=? AND status=\'done\'',
                        (f'publication_gate_{decision.disposition}:{decision.reason}', row['job_id']))
        return False
    bank = briefing_key(row.get('title') or '') if (
        decision is not None and kind == 'market_news' and not required
        and decision.disposition in {'direct', 'digest'}) else ''
    published = _published_time(row['published_at']) if bank else None
    briefing = bool(bank and published)
    hourly_enabled = enabled()
    grouping = style(row) if hourly_enabled or (decision and not required) else None
    conference = bool(gated_digest
                      and grouping and grouping[0] == 'conference')

    def immediate():
        return not (required or gated_digest or briefing or conference) and enqueue_telegram(
            cur, key, kind, message, published_at=row['published_at'])

    if briefing:
        grouping = ('briefing', GATE_IDENTITY_PREFIX + VERSION + '|' + bank)
    elif conference:
        grouping = ('conference', GATE_IDENTITY_PREFIX + VERSION + '|' + grouping[1])
    elif gated_digest:
        grouping = ('hourly', GATE_IDENTITY_PREFIX + VERSION) if hourly_enabled else None
    elif not hourly_enabled or (decision is not None and decision.disposition == 'direct' and not required):
        grouping = None
    if not grouping or kind not in NEWS_KEYS or (kind == 'position_news' and not required):
        return immediate()
    mode = state(cur)
    if mode['mode'] != 'phase1' or not publication_allowed(cur,key,kind,row['published_at']):
        return False
    boundary = os.getenv('TELEGRAM_NEWS_NOT_BEFORE', '').strip()
    from news_pipeline import _parse_time
    if boundary and _parse_time(row['published_at']) < _parse_time(boundary):
        return False
    if briefing and (forecast := projection(row)):
        title = forecast.hebrew()
    title, _ = qualified_copy(row.get('title'), title, '')
    title = ' '.join(hide_relay_branding(title).split())
    if require_facts() and message_reason(row, title):
        from news_copy import complementary_text

        fact = ' '.join(hide_relay_branding(complementary_text(title, detail)).split())
        if not fact or message_reason(row, title + ' — ' + fact):
            return immediate()
        title += ' — ' + fact
    destination = _route(row, kind, title)
    if destination == 'buyback_activity':
        from sec_activity_topics import destination as activity_thread
        if not activity_thread(destination, row['published_at'], now):
            return False
        from news_event_selection import buyback_issuer
        from news_quality import source_facts
        original = row['title']
        issuer = buyback_issuer(original)
        if issuer and not source_facts(row)['source_excerpt']:
            action = ('דיווחה על עסקאות ועל השלמת' if 'transactions' in original.lower() else 'השלימה את')
            title = f'{issuer} {action} תוכנית הרכישה העצמית של מניותיה'
    if decision is not None and kind == 'stock_news' and destination in {'market_news', 'buyback_activity'}:
        tickers = _market_headline_tickers(cur, row, tickers)
    if destination == 'analyst_update':
        from news_analyst_presentation import analyst_headline

        title = analyst_headline(row.get('title'), title)
    if destination in ('market_news', 'watchlist_news') and required:
        from news_event_selection import undated_completion
        from news_quality import source_facts
        facts = source_facts(row)
        if undated_completion(facts['title'], facts['source_excerpt']):
            title = 'מועד ההשלמה לא צוין בכותרת · ' + title
    binding = _destination(destination)
    if not binding:
        return immediate()
    group, identity = grouping
    single = group == 'hourly' and single_posts_enabled()
    close = closed_hour(published if briefing else now)
    event_hour = (_stamp(closed_hour(_parse_time(row['published_at']))) if group=='conference' else '')
    article = dict(news_id=row['id'], version=row.get('content_hash') or 'v1', title=title, tickers=list(tickers))
    if (kind in ('stock_news', 'watchlist_news') and row.get('_impact_review')
            and len(article['tickers']) == 1 and row.get('content_hash')):
        article['impact_review'] = row['_impact_review']
    if briefing:
        article['briefing_bank'] = bank
    if (not public_headline_complete(row.get('title'), title)
            or not fits(render(group, close, [article], compact=gated_digest, single=single))):
        return immediate()
    if required or gated_digest or briefing or conference:
        article['original_kind'] = kind
    if claimed_id is None and cur.execute("SELECT 1 FROM scanner_telegram_outbox WHERE dedupe_key=?",(key,)).fetchone():
        return False

    def record_member(parent):
        # This durable receipt uses the original key and cannot be claimed by
        # either sender. The aggregate row is the only actual Telegram send.
        if claimed_id is not None:
            cur.execute("""UPDATE scanner_telegram_outbox SET status='news_digest_member',message=?,last_error=NULL
                WHERE id=? AND status='sending' AND dedupe_key=?""", (parent, claimed_id, key))
            if cur.rowcount != 1:
                raise RuntimeError('news_digest_claim_lost')
            return True
        cur.execute("INSERT INTO scanner_telegram_outbox "
                    "(dedupe_key,event_type,message,status,attempts,next_attempt_at,created_at) "
                    "VALUES(?,?,?,'news_digest_member',0,?,?)",
                    (key,kind,parent,_stamp(now),_stamp(now)))
        return True

    family_parts = [binding, str(mode['epoch']), destination, group, identity, event_hour, _stamp(close)]
    if single:
        # Use the same durable envelope as old pages so rollback can still
        # deliver the record. A stable article key forbids sharing its row.
        family_parts.extend(('single', key))
    family = hashlib.sha256('|'.join(family_parts).encode()).hexdigest()
    prefix = f'news-digest:v1:{family}:'
    first_due = close if group == 'hourly' else now + (
        BRIEFING_WAIT if briefing or conference else timedelta(seconds=90))
    if single:
        first_due = now
    for _ in range(3):
        last = cur.execute("""SELECT id,dedupe_key,status,message,next_attempt_at,attempts
            FROM scanner_telegram_outbox WHERE dedupe_key LIKE ? ORDER BY id DESC LIMIT 1""",
            (prefix+'%',)).fetchone()
        if last:
            payload = json.loads(last['message'])
            if any(item['news_id']==article['news_id'] and item['version']==article['version']
                   for item in payload['articles']):
                return record_member(last['dedupe_key']) if claimed_id is not None else False
            combined = payload['articles']+[article]
            if (not single and last['status']==PENDING and not last['attempts']
                    and _parse_time(last['next_attempt_at']) > now
                    and fits(render(group,close,combined,compact=gated_digest))):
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
        if single:
            payload['single_post'] = True
        cur.execute("""INSERT INTO scanner_telegram_outbox
            (dedupe_key,event_type,message,status,attempts,next_attempt_at,created_at)
            VALUES(?,?,?,?,0,?,?) ON CONFLICT(dedupe_key) DO NOTHING""",
            (prefix+str(page),EVENT,json.dumps(payload,ensure_ascii=False),PENDING,_stamp(first_due),_stamp(now)))
        if cur.rowcount:
            return record_member(prefix+str(page))
    return immediate()


def divert_claimed_yahoo(row, now):
    """Convert a never-attempted standalone notice, preserving its durable key."""
    from database import begin_write_transaction, get_db_connection, using_postgres

    kind = row['event_type']
    if kind not in NEWS_KEYS or not yahoo_only():
        return False
    key = row['dedupe_key']
    parts = key.split(':')
    fingerprint_key = kind == 'position_news' and parts[0] == 'position-news' and len(parts) == 2
    if not fingerprint_key and (len(parts) not in (3, 4) or parts[0] != NEWS_KEYS[kind]
                                or not parts[1].isdigit()):
        return False
    with get_db_connection() as conn:
        cur = conn.cursor()
        source = cur.execute('SELECT * FROM scanner_news WHERE fingerprint=?' if fingerprint_key
                             else 'SELECT * FROM scanner_news WHERE id=?',
                             (parts[1] if fingerprint_key else int(parts[1]),)).fetchone()
        if not source or not _required(dict(source)):
            return False
        if not using_postgres():
            begin_write_transaction(cur)
        lease = cur.execute("SELECT attempts FROM scanner_telegram_outbox WHERE id=? AND status='sending'"
                            + ' AND next_attempt_at=?' + (' FOR UPDATE' if using_postgres() else ''),
                            (row['id'], row.get('_claimed_until', row['next_attempt_at']))).fetchone()
        if not lease:
            return True
        source = dict(source)
        from news_publication_gate import publication_decision

        version = source.get('content_hash') or 'v1'
        tickers = (source.get('ticker'),) if fingerprint_key else (parts[3].split(',') if len(parts) == 4 else ())
        verdict = publication_decision(cur, source, kind, tuple(filter(None, tickers)))
        if not fingerprint_key and parts[2] == version and verdict and verdict.reason == 'confirmed_urgent_issuer_release':
            return False
        previous_error = row.get('_claim_previous_error', row.get('last_error'))
        if (not lease['attempts'] and previous_error != 'stale_dispatch_lease_recovered'
                and (fingerprint_key or parts[2] == version)
                and source.get('analysis_status') in {'analyzed', 'public_translated'}
                and not source.get('analysis_error') and not source.get('duplicate_of')
                and queue_or_send(cur, source, key, kind, row['message'], now,
                                  title=source.get('title_he') or '', detail=source.get('summary_he') or '',
                                  tickers=tuple(filter(None, tickers)),
                                  claimed_id=row['id'])):
            return True
        cur.execute("""UPDATE scanner_telegram_outbox SET status='cancelled',
            last_error='yahoo_standalone_disabled' WHERE id=? AND status='sending'""", (row['id'],))
        return True


def _source_signature(row):
    from news_quality import source_facts

    facts = source_facts(row)
    # Preserve numbers, punctuation, and qualification. A changed fact should
    # survive the delivery-time recheck even if the event has an earlier receipt.
    headline = re.sub(r'\s*\|FJ\s*$', '', facts['title'], flags=re.I)
    return (' '.join(headline.split()).casefold(), row['published_at'][:10],
            ' '.join(facts['source_excerpt'].split()).casefold())


def _published_elsewhere(conn, now):
    """Recheck recent confirmed direct publications without a fresh AI call."""
    from news_events.control import NEWS_TYPES

    events = sorted(NEWS_TYPES)
    placeholders = ','.join('?' for _ in events)
    receipts = conn.execute(f"""SELECT dedupe_key,event_type FROM scanner_telegram_outbox
        WHERE status='sent' AND next_attempt_at>=? AND sent_at<=?
        AND event_type IN ({placeholders}) ORDER BY next_attempt_at DESC,id DESC LIMIT 512""",
        (_stamp(now-timedelta(hours=36)), _stamp(now), *events)).fetchall()
    versions = {}
    for receipt in receipts:
        parts = receipt['dedupe_key'].split(':')
        if len(parts) in (3, 4) and parts[0] == NEWS_KEYS[receipt['event_type']] and parts[1].isdigit():
            versions.setdefault(int(parts[1]), set()).add(parts[2])
    if not versions:
        return set()
    slots = ','.join('?' for _ in versions)
    return {_source_signature(dict(n)) for n in conn.execute(
        f'''SELECT id,provider,content_hash,title,source_facts_json,published_at
            FROM scanner_news WHERE id IN ({slots})''', tuple(versions))
        if n['provider'] and n['provider'] not in YAHOO_PROVIDERS
        and (n['content_hash'] or 'v1') in versions[n['id']]}


class _Story(NamedTuple):
    headline: str
    day: str
    document: str
    passages: frozenset[str]
    comparison: ReleaseComparison | None = None
    published_at: datetime | None = None
    comparison_details: frozenset[str] = frozenset()
    projection: Projection | None = None
    market_identity: tuple[str, ...] = ()
    market_figures: frozenset[str] = frozenset()
    increase: Bid | None = None
    target_note: tuple | None = None


def _story(row):
    from news_confirmed_market_event import confirmed_market_event
    from news_events.model import strong_reference
    from news_pipeline import _published_time
    from news_quality import source_facts

    from news_target_pairs import target

    headline, day, excerpt = _source_signature(row)
    headline = headline.rstrip('.!?')
    url = row['url']
    # Preserve embedded abbreviations, decimal points, and negations.
    passages = frozenset(part.strip().rstrip('.!?') for part in re.split(r'(?<!\b[a-z])[.!?]+(?=\s|$)', excerpt)
                         if part.strip() and part.strip().rstrip('.!?') != headline)
    facts = source_facts(row)
    comparison = release_comparison(facts['title'])
    original = ' '.join(facts['title'].casefold().split())
    details = frozenset(
        text for line in facts['source_excerpt'].splitlines()
        if (text := ' '.join(line.casefold().split()))
        and text != original
        and not re.fullmatch(r'\(?@[\w]+\)?', text)
    ) if comparison else frozenset()
    event = confirmed_market_event(facts['title'])
    identity = (event.kind, *event.identity) if event and event.identity else ()
    figures = frozenset(re.findall(r'(?<![\d.])\d+(?:[.,]\d+)*', headline)) if identity else frozenset()
    from news_macro_routing import pmi_identity
    from news_inventory_print import inventory_identity
    if observation := pmi_identity(facts) or inventory_identity(facts):
        identity, figures, passages = observation, frozenset(observation[-2:]), frozenset()
    return _Story(headline, day, url if strong_reference(url) else '', passages, comparison,
                  _published_time(row['published_at']) if (comparison or identity) else None,
                  details, projection(row), identity, figures, bid(row) if not excerpt else None, target(row))


def _same_story(left, right):
    from news_events.factual_evidence import FACT

    if left.day != right.day:
        return False
    return (
        bool(left.document and left.document == right.document)
        or (left.headline == right.headline and len(left.headline.split()) >= 6
            and (FACT.search(left.headline) or bool(left.passages & right.passages)))
        or ((left.headline in right.passages or right.headline in left.passages)
            and any(len(passage.split()) >= 12 and FACT.search(passage)
                    for passage in left.passages & right.passages))
    )


def _same_release(left, right):
    if not (left.comparison and right.comparison and left.published_at and right.published_at):
        return False
    a, b = left.comparison, right.comparison
    return (left.day == right.day
            and abs(left.published_at - right.published_at) <= timedelta(minutes=15)
            and (not a.period or not b.period or a.period == b.period)
            and a._replace(period='') == b._replace(period=''))


def _sent_digest_articles(conn, row, payload, now):
    # Legacy pages have no record of which eligible items survived rendering.
    receipts = conn.execute('''SELECT message FROM scanner_telegram_outbox
        WHERE status='sent' AND event_type=? AND id<>? AND sent_at<=?
        AND next_attempt_at>=? ORDER BY next_attempt_at DESC,id DESC LIMIT 48''',
        (EVENT, row['id'], _stamp(now), _stamp(now-timedelta(hours=36))))
    sent = []
    for receipt in receipts:
        try:
            page = json.loads(receipt['message'])
            if any(page.get(k) != payload[k] for k in ('group', 'epoch', 'destination', 'binding')):
                continue
            if payload['group'] == 'briefing' and any(page.get(k) != payload[k] for k in ('identity', 'close')):
                continue
            if isinstance(page.get('published_articles'), list):
                sent.extend(page['published_articles'])
        except (ValueError, TypeError, AttributeError):
            continue
    sent = [item for item in sent[:512] if isinstance(item, dict)
            and type(item.get('news_id')) is int and isinstance(item.get('title'), str)
            and isinstance(item.get('tickers'), list)]
    if not sent:
        return []
    ids = list(dict.fromkeys(article['news_id'] for article in sent))
    slots = ','.join('?' for _ in ids)
    sources = {source['id']:dict(source) for source in conn.execute(
        f'SELECT id,title,source_facts_json,published_at,fetched_at,content_hash,url FROM scanner_news WHERE id IN ({slots})', ids)}
    return [(_story(sources[article['news_id']]), article) for article in sent
            if article['news_id'] in sources and
            (sources[article['news_id']]['content_hash'] or 'v1') == article.get('version')]


def _fold_story(story, article, prior, detail):
    from news_copy import complementary_text

    article_tickers = set(article['tickers'])
    if story.target_note:
        from news_target_pairs import covered
        for other, shown in prior:
            if article_tickers == set(shown['tickers']) and covered(story.target_note, other.target_note, article_tickers):
                return shown, ''
    if story.increase and article_tickers:
        for other, shown in prior:
            if article_tickers == set(shown['tickers']) and same_raise(story.increase, other.increase):
                return shown, ''
    if story.market_identity and story.published_at:
        for other, shown in prior:
            if (other.market_identity == story.market_identity and other.day == story.day
                    and other.published_at and abs(story.published_at - other.published_at) <= timedelta(hours=1)
                    and article_tickers <= set(shown['tickers'])):
                if story.market_figures <= other.market_figures and story.passages <= other.passages:
                    return shown, ''
                extra = complementary_text(article['title'], detail, shown.get('published_copy', shown['title']))
                return shown, article['title'] + (' — ' + ' '.join(extra.split()) if extra else '')
    releases = [(other, shown) for other, shown in prior if _same_release(story, other)
                and article_tickers <= set(shown['tickers'])]
    if releases:
        known_details = set().union(*(other.comparison_details for other, _ in releases))
        peer = releases[0][1]
        if story.comparison_details <= known_details:
            return peer, ''
        shown = [item.get('published_copy', item['title']) for _, item in releases]
        extra = complementary_text(article['title'], detail, *shown)
        if extra:
            return peer, ' '.join(extra.split())
    peers = [(other, shown) for other, shown in prior if _same_story(story, other)
             and article_tickers <= set(shown['tickers'])]
    if not peers:
        return None, article['title']
    known_passages = set().union(*(other.passages for other, _ in peers))
    known_headlines = {other.headline for other, _ in peers}
    headline_shown = story.headline in known_headlines
    if headline_shown and story.passages <= known_passages | known_headlines:
        return peers[0][1], ''
    # A different headline may itself carry a correction. Keep it visible
    # when the event match came from its document or a quoted source passage.
    peer = next((shown for other, shown in peers if other.headline == story.headline), peers[0][1])
    shown_text = [shown.get('published_copy', shown['title']) for _, shown in peers]
    detail = complementary_text(article['title'], detail, *shown_text)
    if not headline_shown:
        return peer, article['title'] + (' — ' + ' '.join(detail.split()) if detail else '')
    return (peer, ' '.join(detail.split())) if detail else (None, article['title'])


def duplicate_direct_notice(conn, notice, now):
    """Suppress only exact facts already sent to the same public destination."""
    from news_events.control import state
    from news_publication_gate import enabled as gate_enabled

    kind = notice['event_type']
    if kind not in {'market_news', 'watchlist_news', 'stock_news'} or not gate_enabled():
        return False
    parts = notice['dedupe_key'].split(':')
    if len(parts) not in (3, 4) or parts[0] != NEWS_KEYS[kind] or not parts[1].isdigit():
        return False
    row = conn.execute('SELECT * FROM scanner_news WHERE id=?', (int(parts[1]),)).fetchone()
    if not row or row['provider'] == 'global_voices' or (row['content_hash'] or 'v1') != parts[2]:
        return False
    source = dict(row)
    destination = _route(source,kind,source.get('title_he') or '')
    binding = _destination(destination)
    if not binding or (destination != 'macro_news' and _destination(kind) != binding):
        return False
    payload = dict(group='hourly',epoch=state(conn)['epoch'],destination=destination,binding=binding)
    tickers = set(parts[3].split(',')) if len(parts)==4 else set()
    story = _story(source)
    return any(other.headline == story.headline and _same_story(story,other)
               and story.passages <= other.passages | {other.headline} and tickers <= set(shown['tickers'])
               for other, shown in _sent_digest_articles(conn,notice,payload,now))


def _delivery_content(conn, row, now):
    """Revalidate evidence, destination and active watch membership at send."""
    from news_events.control import state
    from news_pipeline import _parse_time
    from news_watchlist_editorial import public_watchlist_subject
    from news_quality import public_headline_complete
    from news_public_noise import public_noise_reason
    from news_public_facts import enabled as require_facts, message_reason
    from news_publication_gate import COMPATIBLE_DIGEST_VERSIONS, enabled as gate_enabled, publication_decision
    from news_publication_receipts import duplicate, evidence, history

    payload = json.loads(row['message'])
    gated = payload['identity'].startswith(GATE_IDENTITY_PREFIX)
    group = payload['group']
    briefing = group == 'briefing'
    grouped = gated and group in {'briefing','conference'}
    gate_version, _, event_key = payload['identity'][len(GATE_IDENTITY_PREFIX):].partition('|')
    mode = state(conn)
    boundary = os.getenv('TELEGRAM_NEWS_NOT_BEFORE','').strip()
    destination = payload['destination']
    due = _parse_time(payload['due'])
    if ((not grouped and not enabled()) or row['event_type']!=EVENT or payload['version']!=1
            or destination not in DESTINATIONS or _destination(destination)!=payload['binding']
            or mode['mode']!='phase1' or mode['epoch']!=payload['epoch']
            or (briefing and (not grouped or not event_key or destination not in {'market_news','macro_news'}))
            or (gated and (gate_version not in COMPATIBLE_DIGEST_VERSIONS or group not in ('hourly','briefing','conference')
                           or bool(event_key) != grouped))
            or not timedelta(0) <= now-due <= timedelta(hours=2)):
        return None
    articles = payload['articles']
    single = payload.get('single_post') is True
    if single and (group != 'hourly' or len(articles) != 1):
        return None
    retained_ids = tuple(item['news_id'] for item in articles)
    if not retained_ids:
        return None
    slots = ','.join('?' for _ in retained_ids)
    retained = {n['id']:dict(n) for n in conn.execute(f'SELECT * FROM scanner_news WHERE id IN ({slots})',retained_ids)}
    track_receipts = gate_enabled()
    published = _published_elsewhere(conn,now) if not track_receipts and any(
        _required(n) for n in retained.values()) else set()
    published_headlines = {(headline, day) for headline, day, _ in published}
    watched = {}
    if destination=='watchlist_news':
        for n in conn.execute('SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1'):
            watched[n['ticker']]=n['company']
    close = _parse_time(payload['close'])
    current = []
    included = []
    parents = {}
    hourly = group == 'hourly'
    prior = _sent_digest_articles(conn, row, payload, now) if hourly or briefing else []
    briefing_candidates = []
    confirmed = history(conn,now) if track_receipts else []
    page_receipts = []
    for index, article in enumerate(articles):
        n = retained.get(article['news_id'])
        if (not n or (n.get('content_hash') or 'v1')!=article['version']
                or n.get('analysis_status') not in {'analyzed','public_translated'}
                or n.get('analysis_error') or n.get('duplicate_of')
                or public_noise_reason(n) or not public_headline_complete(n.get('title'),article['title'])
                or (not gated and style(n)!=(payload['group'],payload['identity']))
                or (mode['not_before'] and _parse_time(n['published_at'])<_parse_time(mode['not_before']))
                or (boundary and _parse_time(n['published_at'])<_parse_time(boundary))):
            continue
        origin = article.get('original_kind')
        if gated:
            verdict = publication_decision(conn,n,origin,article['tickers'])
            if (verdict is None or verdict.disposition not in ({'direct','digest'} if briefing else {'digest'})
                    or _route(n,origin,article['title']) != destination):
                continue
            if briefing and (briefing_key(n['title']) != event_key or _required(n)
                             or closed_hour(_parse_time(n['published_at'])) != close):
                continue
            if group == 'conference' and style(n) != ('conference',event_key):
                continue
        elif origin is not None and (not _required(n) or _route(n,origin,article['title']) != destination):
            continue
        companies = {}
        if destination == 'buyback_activity':
            from sec_activity_topics import destination as activity_thread
            if not origin or not activity_thread(destination, n['published_at'], now):
                continue
        if track_receipts and origin == 'stock_news' and destination in {'market_news', 'buyback_activity'}:
            article = {**article, 'tickers': _market_headline_tickers(conn.cursor(), n, article['tickers'], companies=companies)}
        if payload['group']=='conference' and _stamp(closed_hour(_parse_time(n['published_at'])))!=payload['event_hour']:
            continue
        if destination=='watchlist_news':
            tickers = [t for t in article['tickers'] if t in watched and public_watchlist_subject(n,t,watched[t])[0]]
            if not tickers:
                continue
            article = {**article,'tickers':tickers}
        if gated or _required(n):
            signature = _source_signature(n)
            headline, day, excerpt = signature
            if signature in published or (not excerpt and (headline, day) in published_headlines):
                continue
            if (headline, day) in published_headlines:
                from news_copy import complementary_text
                from news_presentation import hide_relay_branding

                detail = hide_relay_branding(complementary_text(article['title'], n.get('summary_he')))
                if not detail:
                    continue  # The forwarded headline would add no visible new fact.
                article = {**article, 'title': article['title'] + ' — ' + ' '.join(detail.split())}
                if not fits(render(payload['group'], close, current+[article]+articles[index+1:],compact=gated)):
                    continue
        if destination == 'analyst_update':
            from news_analyst_presentation import supported_symbols, clear_target_comparison
            from news_pipeline import _company_for_ticker

            symbols = supported_symbols(n['title'], article['tickers'], lambda t: _company_for_ticker(conn.cursor(), t))
            article = {**article, 'title': clear_target_comparison(article['title']), 'tickers': symbols}
        from news_copy_evidence import unattributed_valuation
        from news_source_signals import estimated_amounts_supported
        from news_quality import source_facts
        from news_target_pairs import conflicting_prior
        if destination in ('market_news', 'analyst_update') and conflicting_prior(conn.cursor(), n):
            continue
        facts = source_facts(n)
        from news_editorial_context import context_copy
        from news_claim_context import claim_copy, context_missing
        copy = (claim_copy(facts['title'], facts['source_excerpt']) if destination == 'macro_news'
                else context_copy(facts) if destination in {'market_news', 'analyst_update'} else None)
        if copy:
            article = {**article, 'title': copy}
        from news_opinion_evidence import fare_feedback
        from news_commodity_units import unit_feedback
        from news_valuation_evidence import valuation_feedback
        from news_contract_evidence import contract_feedback
        from news_fiscal_context import fiscal_feedback
        from news_legal_evidence import legal_feedback
        from news_share_roles import share_feedback
        if context_missing(facts['title'], facts['source_excerpt'], article['title']):
            continue
        if share_feedback(facts['title'], facts['source_excerpt'], article['title']):
            continue
        if legal_feedback(facts['title'], article['title'], facts['source_excerpt']):
            continue
        if fiscal_feedback(facts['title'], facts['source_excerpt'], article['title']):
            continue
        if contract_feedback(facts['title'], facts['source_excerpt'], article['title']):
            continue
        if valuation_feedback(facts['title'], facts['source_excerpt'], article['title']):
            continue
        if unit_feedback(facts['title'], facts['source_excerpt'], article['title']):
            continue
        if fare_feedback(facts['title'], article['title'], facts['source_excerpt']):
            continue
        if unattributed_valuation(facts['title'] + ' ' + facts['source_excerpt'], article['title']):
            continue
        if not estimated_amounts_supported(facts['title'], facts['source_excerpt'], article['title']):
            continue
        guard_enabled = require_facts()
        if guard_enabled and message_reason(n, article['title']):
            continue
        increment = None
        if track_receipts and destination in {'market_news','macro_news'}:
            from news_macro_release_groups import digest_increment

            increment = digest_increment(conn, n, now)
            if increment == '':
                continue
            if increment and not message_reason(n, increment):
                article = {**article, 'title': increment.replace('\n', ' · ')}
            else:
                increment = None
        from news_event_selection import sector_subject
        stock_label = origin == 'stock_news' and sector_subject(n['title']) == n['title']
        if destination != 'macro_news' and (article['tickers'] or stock_label or origin == 'watchlist_news'
                                             or destination in {'watchlist_news', 'analyst_update'}):
            from news_direction_routing import _tickers
            from telegram_topics import stock_impact_enabled

            if stock_impact_enabled():
                shown = _tickers(article['tickers'])
                symbol = next(iter(shown)) if len(shown) == 1 else None
                company = watched.get(symbol) or companies.get(symbol)
                article = _impact_article(n, article, destination, increment, company)
        proof = evidence(n,article['title'],destination,article['tickers'],mode['epoch']) if track_receipts else None
        if duplicate(proof,confirmed) or (not briefing and duplicate(proof,page_receipts)):
            continue
        if briefing:
            briefing_candidates.append((_story(n), {**article, 'briefing_bank': event_key}))
            continue
        if not hourly:
            current.append(article)
            included.append({k: article[k] for k in ('news_id','version','title','tickers')})
            if proof:
                page_receipts.append(proof)
            continue
        from news_presentation import hide_relay_branding

        story = _story(n)
        detail = hide_relay_branding(n.get('summary_he') or '')
        parent, addition = (None, article['title']) if increment else _fold_story(story, article, prior, detail)
        if not addition:
            continue
        published_copy = article['title']
        anchor = parents.get(parent['news_id']) if parent is not None else None
        if parent is not None and guard_enabled:
            final_copy = anchor['title'] + '\n' + addition if anchor is not None else addition
            if message_reason(n, final_copy):
                parent = anchor = None
        if anchor is not None:
            updates = anchor.setdefault('updates', [])
            updates.append(addition)
            if fits(render(payload['group'], close, current + articles[index+1:],compact=gated)):
                published_copy = addition
            else:
                updates.pop()
                anchor = None
        if anchor is None:
            if parent is not None and parent['news_id'] not in parents:
                update = {**article, 'title': 'עדכון · ' + addition}
                if fits(render(payload['group'], close, current + [update] + articles[index+1:],compact=gated)):
                    article = update
                    published_copy = addition
            current.append(article)
            anchor = article
        parents[article['news_id']] = anchor
        receipt = {key: article[key] for key in ('news_id', 'version', 'title', 'tickers')}
        receipt['published_copy'] = published_copy
        if 'display_stock_impact' in article:
            receipt['display_stock_impact'] = article['display_stock_impact']
        prior.append((story, receipt))
        included.append(receipt)
        if proof:
            if published_copy != article['title']:
                proof = evidence(n,published_copy,destination,article['tickers'],mode['epoch'])
            if proof:
                page_receipts.append(proof)
    if briefing:
        for article in distinct_members(briefing_candidates, prior):
            proof = evidence(retained[article['news_id']],article['title'],destination,
                             article['tickers'],mode['epoch']) if track_receipts else None
            if duplicate(proof,page_receipts):
                continue
            current.append(article)
            included.append({k: article[k] for k in ('news_id','version','title','tickers')})
            if proof:
                page_receipts.append(proof)
    if not current:
        return None
    text = render(payload['group'], close, current, compact=gated, single=single)
    return (destination, text, included, page_receipts) if fits(text) else None


def delivery_message(conn, row, now):
    content = _delivery_content(conn, row, now)
    return content[:2] if content else None


def deliver(row, cfg, now, send):
    """Retry a confirmed rate-limit response; never blindly repeat a send."""
    from database import get_db_connection
    from news_publication_receipts import remember

    with get_db_connection() as conn:
        try:
            from news_target_pairs import competing_note
            page = json.loads(row['message'])
            if cfg.get('telegram_enabled') and (resume := competing_note(conn, row, page, now)):
                # Keep the original eligibility window. Never cancel on an unconfirmed peer.
                conn.execute("""UPDATE scanner_telegram_outbox SET status=?,next_attempt_at=?
                    WHERE id=? AND status=? AND next_attempt_at=?""",
                    (PENDING, resume, row['id'], SENDING, row['next_attempt_at']))
                return PENDING
            content = _delivery_content(conn,row,now) if cfg.get('telegram_enabled') else None
        except (ValueError,TypeError,KeyError,AttributeError):
            content = None
    status, error, next_due = 'cancelled', 'news_digest_no_current_articles_or_route', row['next_attempt_at']
    payload = row['message']
    if content:
        destination, text, included, receipts = content
        result = send(text,cfg,destination,analyst_update=False,company_report=False,require_receipt=True)
        if result == 'sent':
            status, error = 'sent', None
            if included:
                payload = json.dumps({**json.loads(payload), 'published_articles': included}, ensure_ascii=False)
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
        updated = conn.execute("""UPDATE scanner_telegram_outbox
            SET status=?,attempts=attempts+?,next_attempt_at=?,sent_at=?,last_error=?,message=?
            WHERE id=? AND status=? AND next_attempt_at=?""",
            (status,int(bool(content)),next_due,_stamp(now) if status=='sent' else None,error,payload,
             row['id'],SENDING,row['next_attempt_at']))
        if updated.rowcount and status == 'sent':
            remember(conn,receipts,now)
    return status
