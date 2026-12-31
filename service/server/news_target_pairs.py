"""Correlate a stock-move recap with the actual broker note in the same intake."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import re
from typing import NamedTuple

from news_analyst_presentation import source_target
from news_quality import source_facts

_NAME = r"[A-Z][\w&.’'-]*(?: [A-Z][\w&.’'-]*){0,4}"
# Only price-performance context is redundant. Earnings, filings, agreements
# and other independent catalysts are not eligible for compaction.
_RECAP = re.compile(
    rf"(?P<label>{_NAME}) (?i:stock|shares) (?i:(?:heads for|faces|posts|extends) "
    r"(?:[a-z-]+ ){0,3}(?:monthly|weekly|daily) (?:decline|loss|gain|rally)|"
    r"(?:falls?|rises?|gains?|drops?|slips?|slides?|jumps?)) (?i:as|after) "
    rf"(?P<broker>{_NAME}) (?P<verb>(?i:cuts|lowers|raises|lifts)) "
    rf"(?:(?i:price target on) (?P<on>{_NAME})|(?P<pre>{_NAME}) (?i:price target))"
    r"(?:\s*[—–:-]\s*(?i:what investors (?:need to|should) know))?\.?")
_SUFFIX = re.compile(r" (?:inc|corporation|corp|ltd|plc|global|holdings)\.?$", re.I)


class Target(NamedTuple):
    broker: str
    issuer: str
    up: bool
    batch: str
    day: str
    amounts: tuple
    label: str


def target(row, *, include_rating=False):
    if 'target' not in (row.get('title') or '').lower() or not row.get('fetched_at'):
        return None
    facts = source_facts(row)
    title = ' '.join(facts['title'].split())
    if len(title) > 240 or ' '.join(facts['source_excerpt'].split()) not in ('', title):
        return None
    try:
        stamp = datetime.fromisoformat(row['published_at'].replace('Z', '+00:00'))
        if not stamp.tzinfo:
            return None
        day = stamp.astimezone(timezone.utc).date().isoformat()
    except (AttributeError, ValueError, KeyError):
        return None
    amounts, label = (), ''
    if m := source_target(title):
        if (m['rating'] and not include_rating) or m['upside']:
            return None
        old, new = (Decimal(m[key].replace(',', '')) for key in ('old', 'new'))
        up = new > old
        if old == new or (m['verb'] != 'Adjusts' and up != (m['verb'] == 'Raises')):
            return None
        amounts = (m['unit'], old, new)
    elif m := _RECAP.fullmatch(title):
        up = m['verb'].lower() in ('raises', 'lifts')
        label = m['label'].casefold()
    else:
        return None
    subject = m['on'] or m['pre']
    if amounts and m['pre'] and ' Price Target ' in title:
        subject = subject.removesuffix(' Price')
    issuer = _SUFFIX.sub('', subject).casefold()
    return Target(m['broker'].casefold(), issuer, up, row['fetched_at'], day, amounts, label)


def covered(recap, note, tickers):
    return bool(recap and note and not recap.amounts and note.amounts and len(tickers) == 1
                and recap.label in (recap.issuer, next(iter(tickers)).casefold())
                and recap[:5] == note[:5])


def prefer_note(rows):
    """Swap only unambiguous public peers. Both must still pass all gates."""
    pairs = {}
    for i, row in enumerate(rows):
        if row.get('scope') != 'universe' or row.get('signal_id') or row.get('thesis'):
            continue
        if not (claim := target(row)):
            continue
        try:
            symbols = json.loads(row.get('verified_tickers_json') or '[]')
        except (TypeError, ValueError):
            continue
        if isinstance(symbols, list) and len(symbols) == 1 and isinstance(symbols[0], str):
            pairs[i] = claim, symbols
    for i, (claim, symbols) in pairs.items():
        peers = [j for j, (note, other) in pairs.items() if symbols == other and covered(claim, note, symbols)]
        if len(peers) == 1 and peers[0] > i:
            j = peers[0]
            rows[i], rows[j] = rows[j], rows[i]
            pairs[i], pairs[j] = pairs[j], pairs[i]
    return rows


def competing_note(conn, row, payload, now):
    """A concurrent note is not a receipt. Yield only this recap's claim.

    Check before reading confirmed receipts so an already committed delivery
    is handled by the normal history path. No network call or extra attempt.
    """
    if not payload.get('single_post') or payload.get('destination') != 'analyst_update':
        return False
    article, = payload['articles']
    symbols = article['tickers']
    if len(symbols) != 1:
        return False

    def read(item):
        record = conn.execute('SELECT title,source_facts_json,published_at,fetched_at,content_hash '
                              'FROM scanner_news WHERE id=?', (item['news_id'],)).fetchone()
        if record and (record['content_hash'] or 'v1') == item['version']:
            return target(dict(record))
        return None

    recap = read(article)
    if not recap or recap.amounts:
        return False
    expires = datetime.fromisoformat(payload['due'].replace('Z', '+00:00')) + timedelta(hours=2)
    if now >= expires:
        return None
    for other in conn.execute("""SELECT message,status,next_attempt_at FROM scanner_telegram_outbox
            WHERE event_type='news_digest' AND status IN ('news_digest_sending','news_digest_pending')
            AND id<>?""", (row['id'],)):
        try:
            peer = json.loads(other['message'])
            if not peer.get('single_post') or any(peer[k] != payload[k] for k in
                                                   ('binding', 'epoch', 'destination', 'group')):
                continue
            item, = peer['articles']
            if item['tickers'] == symbols and covered(recap, read(item), symbols):
                due = datetime.fromisoformat(other['next_attempt_at'].replace('Z', '+00:00'))
                if other['status'] == 'news_digest_sending':
                    if due > now:
                        return payload['due']
                elif due <= expires:
                    return other['next_attempt_at']
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
    return False


def conflicting_prior(cur, row):
    """Do not pick between inconsistent comparatives by arrival order."""
    if row.get('scope') != 'universe' or not (claim := target(row, include_rating=True)) or not claim.amounts:
        return False

    def symbol(record):
        try:
            tickers = json.loads(record.get('verified_tickers_json') or '[]')
        except (ValueError, TypeError):
            return None
        if isinstance(tickers, list) and len(tickers) == 1 and isinstance(tickers[0], str):
            return tickers[0]
        return None

    issuer = symbol(row)
    if not issuer:
        return False
    for peer in cur.execute("SELECT title,source_facts_json,published_at,fetched_at,verified_tickers_json "
                            "FROM scanner_news WHERE scope='universe' AND fetched_at=? AND id<>? "
                            "AND title LIKE '%Target%'", (claim.batch, row['id'])).fetchall():
        other = dict(peer)
        if issuer != symbol(other):
            continue
        note = target(other, include_rating=True)
        if (note and note.amounts and claim[:5] == note[:5] and claim.amounts[::2] == note.amounts[::2]
                and claim.amounts[1] != note.amounts[1]):
            return True
    return False
