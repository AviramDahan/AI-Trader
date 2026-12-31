"""Use confirmed same-audience deliveries to deduplicate public news."""
import hashlib
import json
import os
import re
import unicodedata
from datetime import timedelta, timezone
from decimal import Decimal

from news_confirmed_market_event import confirmed_market_event
from news_copy import has_source_detail, without_relay_credits
from news_events.factual_evidence import FACT
from news_publication_review import release_comparison
from news_quality import source_facts

_KEY = 'news_confirmed_publications_v1'
_LIMIT = 512
_WINDOW = timedelta(hours=36)
_KEYS = {'market_news': 'market-news', 'stock_news': 'stock-news',
         'watchlist_news': 'watchlist-news', 'position_news': 'news'}
_PUBLIC = {'market_news', 'macro_news', 'stock_news', 'analyst_update', 'company_report', 'buyback_activity'}
_PERSONAL = {'watchlist_news', 'position_news'}
_RELAY_PREFIX = re.compile(r'^(?:breaking|just in)\s*[:—-]\s*', re.I)
_RELAY_SUFFIX = re.compile(r'\s*\|FJ\s*$', re.I)
_CORRECTION = re.compile(r'\b(?:corrects?|corrected|correction|retracts?|retracted|retraction)\b', re.I)
_PAST_ACTIONS = {
    'announced': 'announces', 'approved': 'approves', 'raised': 'raises',
    'reported': 'reports', 'signed': 'signs', 'launched': 'launches',
    'acquired': 'acquires', 'appointed': 'appoints',
}
_ACTION = re.compile(r'\b(?:' + '|'.join(_PAST_ACTIONS) + r')\b')
_NUMBER = re.compile(r'(?<![\d.])[+-]?\d+(?:,\d{3})*(?:\.\d+)?')
_TICKER = re.compile(r'[A-Z][A-Z0-9.-]{0,14}')
_PAYMENT = re.compile(r'\bpay (?:us)?\$\s*(' + _NUMBER.pattern + r')\s*(billion|bln|bn|b|million|mln|mn|m)\b')
_PAYMENT_HE = re.compile(r'\b(?:תשלם|ישלם|לשלם)\s+(?:(' + _NUMBER.pattern + r')\s+)?(מיליארד|מיליון)\s+דולר\b')


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _plain(value):
    return ' '.join(unicodedata.normalize('NFC', value).casefold().split()).strip().rstrip('.')


def _headline(value):
    normalized = _plain(_RELAY_SUFFIX.sub('', _RELAY_PREFIX.sub('', value.strip())))
    return _ACTION.sub(lambda match: _PAST_ACTIONS[match[0]], normalized)


def _numbers(value):
    return {Decimal(item.replace(',', '')) for item in _NUMBER.findall(value)}


def _watchlist_payment(title, visible, audience):
    """Require the complete payment claim, not an issuer/amount similarity key."""
    from news_event_evidence import reported_company_development

    claim = re.sub(r'^exclusive\s*[:–—-]\s*', '', title)
    if len(audience) == 1:
        claim = claim.removesuffix(' $' + audience[0].casefold()).rstrip('.')
    amount = _PAYMENT.search(claim)
    shown = _PAYMENT_HE.search(visible)
    if not amount or not shown or _NUMBER.findall(claim) != [amount[1]]:
        return ''
    # Hebrew can express "$1 billion" without a digit. Require the matching
    # unit in the payment itself and decline any additional figures.
    if _NUMBER.findall(visible) != ([shown[1]] if shown[1] else []):
        return ''
    unit = 'מיליארד' if amount[2].startswith('b') else 'מיליון'
    if shown[2] != unit or _numbers(amount[1]) != _numbers(shown[1] or '1'):
        return ''
    fact = reported_company_development(claim)
    return claim if fact and fact.kind == 'quantified_enforcement_payment' else ''


def _stamp(at):
    return at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def _binding(topic, direction):
    from telegram_topics import thread_id_for_event

    chat = os.getenv('TELEGRAM_CHAT_ID', '').strip()
    thread = thread_id_for_event(topic, stock_direction=direction)
    if not chat or not thread:
        return None
    # General and directional news can converge on one real thread. Specialist
    # and personal audiences retain their scope even if some IDs coincide.
    lane = 'general' if topic in {'market_news', 'stock_news'} else topic
    return _hash(f'{chat}:{thread}:{lane}')


_FDA_DEVICE = re.compile(
    r"(?P<issuer>[\w&.' -]{1,75}?)(?: \((?P<symbol>[A-Z][A-Z0-9.-]{0,14})\))? "
    r"(?i:wins|gets|secures|obtains|receives) (?:U\.S\. )?FDA (?i:clearance for) "
    r"(?i:(?:its |the )?(?:new )?)(?P<product>[\w -]{3,100} (?i:system|device|platform|monitor|implant))\.?")


def _device_key(title, tickers):
    # The displayed subject has already passed issuer attribution. Do not
    # substitute the discovery ticker, which may be a different issuer.
    if len(tickers) != 1:
        return ''
    match = _FDA_DEVICE.fullmatch(title.strip())
    if (not match or (match['symbol'] and match['symbol'] != tickers[0])
            or not re.search(r'\d', match['product'])
            or re.search(r'\b(?:not|may|if|as|after|and|before|rumor|reportedly|why|could|expects?)\b',
                         match['issuer'], re.I)):
        return ''
    return 'device:' + _hash(tickers[0] + '|' + _plain(match['product']))


def evidence(row, shown, topic, tickers, epoch, direction=None):
    """Snapshot only exact original facts and visible copy, without raw text."""
    if topic not in _PUBLIC | _PERSONAL or row.get('provider') == 'global_voices':
        return None
    if topic in _PERSONAL and not tickers:
        return None
    binding = _binding(topic, direction)
    facts = source_facts(row)
    title = _headline(facts['title'])
    excerpt = facts['source_excerpt']
    comparison = release_comparison(facts['title'])
    market_event = confirmed_market_event(facts['title']) if topic == 'market_news' else None
    if not binding or not title or _CORRECTION.search(title + ' ' + excerpt):
        return None
    from news_pipeline import _published_time
    from telegram_topics import without_news_metadata

    published_at = _published_time(facts['published_at'])
    visible = re.sub(r'https?://\S+', '', without_news_metadata(shown))
    if not published_at or not visible.strip():
        return None
    detail = _plain(excerpt) if has_source_detail(facts['title'], excerpt) else ''
    cleaned = excerpt
    if row.get('provider') == 'telegram_channels' and detail:
        cleaned = without_relay_credits(excerpt)
        detail = _plain(cleaned) if cleaned and _headline(cleaned) != title else ''
    from news_event_selection import deal_key
    deal = deal_key(facts['title'], row) if topic in ('market_news', 'stock_news') and not detail else None
    audience = sorted(set(tickers)) if topic in _PERSONAL else []
    payment = _watchlist_payment(title, visible, audience) if topic == 'watchlist_news' and not detail else ''
    macro_key = None
    if topic == 'macro_news' and not detail:
        from news_macro_identity import release_key
        macro_key = release_key(facts['title'], published_at.year)
        if macro_key and macro_key[0] == 'us-holiday':
            # The Hebrew preposition in ב-5.7% uses a hyphen, not a minus sign.
            visible = re.sub(r'(?<!\w)ב-(?=\d)', 'ב', visible)
    device = _device_key(facts['title'], tickers) if not detail and topic in ('market_news','stock_news') else ''
    from news_macro_routing import pmi_identity
    from news_inventory_print import inventory_identity, inventory_copy
    standalone = not detail and not tickers and topic in ('macro_news','market_news')
    inventory = inventory_identity(facts) if standalone else None
    if inventory:
        # Verbal Hebrew direction replaces the sign. Match the complete
        # deterministic copy, including the forecast and previous change.
        if visible.strip().removeprefix('📰').strip() != inventory_copy(facts['title'], excerpt):
            return None
    elif not payment and not _numbers(title) <= _numbers(visible):
        return None
    observation = (pmi_identity(facts) or inventory) if standalone else None
    from news_headline_roles import purchase_key
    purchase = purchase_key(facts['title']) if not detail and topic in ('market_news','stock_news') else None
    structured = device
    if not (purchase or observation or device or macro_key or deal or comparison or market_event
            or (len(title.split()) >= 6 and (payment or FACT.search(title)))):
        # Some general broadcasts qualify via a fact in the body alone.
        # Match the complete source, never a similar headline or translation.
        # source_facts caps excerpts at 2,000 characters. Never claim exact
        # equality when a correction may have been clipped from the tail.
        if topic != 'market_news' or tickers or len(title.split()) < 8 or not detail or len(excerpt) >= 2000:
            return None
        original = facts['title']
        body = cleaned
        first, _, rest = body.strip().partition('\n')
        if first.strip() == original.strip():
            body = rest
        if not body.strip():
            return None
        title = _plain(_RELAY_SUFFIX.sub('', _RELAY_PREFIX.sub('', original.strip())))
        detail = ' '.join(body.split())
        structured = 'exact:' + _hash(json.dumps([title, detail]))
    if deal:
        identity = _hash(json.dumps(deal[:-1]))
        structured = 'deal:' + identity + ':' + (_hash(str(deal[-1])) if deal[-1] else '')
    if comparison and not detail and comparison.period:
        structured = _hash('|'.join(str(value.normalize()) if isinstance(value, Decimal) else str(value)
                                    for value in comparison))
    if not deal and market_event and market_event.identity and not detail:
        # Numbers represent additional facts. Keep an update if figures change,
        # even when it describes the same entity and action.
        figures = '|'.join(str(number.normalize()) for number in sorted(_numbers(title)))
        structured = _hash('|'.join((market_event.kind, *market_event.identity, figures)))
    if macro_key:
        structured = 'macro:' + _hash(json.dumps(macro_key[:-1])) + ':' + (_hash(macro_key[-1]) if macro_key[-1] else '')
    if purchase:
        structured = 'purchase:' + _hash(json.dumps(purchase))
    if observation and (macro_binding := _binding('macro_news', None)):
        binding = macro_binding
        structured = observation[0] + ':' + _hash(json.dumps(observation))
    return dict(binding=binding, epoch=epoch, day=published_at.date().isoformat(),
                audience=audience,
                title=_hash(payment or title), detail=_hash(detail) if detail else '',
                visible=_hash(_plain(visible)), structured=structured)


def direct_evidence(conn, notice, shown, topic, epoch, direction=None):
    kind = notice['event_type']
    parts = notice['dedupe_key'].split(':')
    if (kind not in _KEYS or len(parts) not in (3, 4)
            or parts[0] != _KEYS[kind] or not parts[1].isdigit()):
        return None
    tickers = parts[3].split(',') if len(parts) == 4 else []
    if any(not _TICKER.fullmatch(ticker) for ticker in tickers):
        return None
    row = conn.execute('SELECT * FROM scanner_news WHERE id=?', (int(parts[1]),)).fetchone()
    if not row or (row['content_hash'] or 'v1') != parts[2]:
        return None
    return evidence(dict(row), shown, topic, tickers, epoch, direction)


def history(conn, now):
    row = conn.execute('SELECT value_json FROM scanner_settings WHERE key=?', (_KEY,)).fetchone()
    if row:
        try:
            value = json.loads(row['value_json'])
            if isinstance(value, list):
                start, end = _stamp(now - _WINDOW), _stamp(now)
                device_start = _stamp(now - timedelta(hours=48))
                return [item for item in value[-_LIMIT:] if isinstance(item, dict)
                        and isinstance(item.get('sent_at'), str) and item['sent_at'] <= end
                        and (device_start if str(item.get('structured')).startswith('device:') else start) <= item['sent_at']]
        except (ValueError, TypeError):
            pass
    return []


def already_sent_exact_market_source(conn, row, now, *, confirmed=None):
    """Save model work only for source facts confirmed for this same audience."""
    from news_analyst_routing import is_analyst_update
    from news_events.control import state
    from news_report_routing import is_company_report

    facts = source_facts(row)
    title, excerpt = facts['title'], facts['source_excerpt']
    if is_analyst_update(title, excerpt) or is_company_report(title, excerpt):
        return False
    from news_macro_routing import enabled as macro_enabled, is_macro_story
    topic = 'macro_news' if macro_enabled() and is_macro_story(row) else 'market_news'
    candidate = evidence(row, title, topic, (), state(conn)['epoch'])
    if not candidate or (excerpt.strip() and not candidate['detail']):
        return False
    identity = ('binding', 'epoch', 'day', 'audience', 'title', 'detail')
    return any(all(prior.get(key) == candidate[key] for key in identity) for prior in (history(conn, now) if confirmed is None else confirmed))


def duplicate(candidate, confirmed):
    if not candidate:
        return False
    for item in confirmed:
        if any(candidate[key] != item.get(key) for key in ('binding', 'epoch', 'audience')):
            continue
        # Period-specific facts may cross midnight within the bounded receipt window.
        if candidate['structured'].startswith(('macro:', 'device:', 'purchase:')) and candidate['structured'] == item.get('structured'):
            return True
        if (candidate['structured'].startswith('macro:') and candidate['structured'].endswith(':')
                and str(item.get('structured')).startswith(candidate['structured'])):
            return True
        if candidate['day'] != item.get('day'):
            continue
        if candidate['structured'] and candidate['structured'] == item.get('structured'):
            return True
        if (candidate['structured'].startswith('deal:') and candidate['structured'].endswith(':')
                and str(item.get('structured')).startswith(candidate['structured'])):
            return True
        if candidate['title'] != item.get('title'):
            continue
        if not candidate['detail'] or (candidate['detail'] == item.get('detail')
                                       and candidate['visible'] == item.get('visible')):
            return True
    return False


def remember(conn, candidates, now):
    entries = [item for item in candidates if item]
    if not entries:
        return
    # The Telegram lease serializes actual sends. Use the same transaction as
    # the outbox ACK; a pending page or a failed attempt cannot suppress news.
    stamp = _stamp(now)
    retained = history(conn, now) + [{**item, 'sent_at': stamp} for item in entries]
    conn.execute('''INSERT INTO scanner_settings(key,value_json,updated_at) VALUES(?,?,?)
        ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at''',
                 (_KEY, json.dumps(retained[-_LIMIT:], separators=(',', ':')), stamp))
