"""Conservative comparison of reported bid increases, never of completed deals."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import re

_NAME = r"[A-Z][\w.'-]*(?: [A-Z][\w.'-]*){0,5}?"
_RAISE = re.compile(
    rf"(?P<lead>{_NAME})(?: (?:and|&) (?P<partner>{_NAME}))? (?i:raises?|increases?) "
    rf"(?:(?P<round>(?i:first|second|third|fourth|fifth|\d+(?:st|nd|rd|th))) )?"
    rf"(?P<target>{_NAME}) (?i:(?:takeover )?bid)"
    r"(?:(?i: to (?:around |about )?)(?P<amount>(?:[$£€]|USD |EUR |GBP )\d+(?:\.\d+)?)"
    r"(?i: (?:a|per) share)|(?i: before (?:[a-z]+ ){0,2}deadline))?\.?"
)


def raised_bid(title):
    if not title or len(title) > 240:
        return None
    match = _RAISE.fullmatch(' '.join(title.split()))
    if not match:
        return None
    fields = match.groupdict('')
    if fields['partner'] and fields['lead'].casefold() == fields['partner'].casefold():
        return None
    if re.search(r'\b(?:may|could|might|plans?|reportedly|rejects?|withdraws?|accepts?|new|revised|final|'
                 r'rumor|possible|considering|expected|denies|drops?|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\b',
                 ' '.join(fields[k] for k in ('lead','partner','target')), re.I):
        return None
    return fields


@dataclass(frozen=True)
class Bid:
    buyers: frozenset
    target: str
    round: str
    amount: str
    published: datetime
    batch: str


def bid(row):
    fields = raised_bid(row.get('title'))
    if not fields or not row.get('fetched_at'):
        return None
    try:
        when = datetime.fromisoformat(row['published_at'].replace('Z', '+00:00'))
    except (ValueError, KeyError, AttributeError, TypeError):
        return None
    if not when.tzinfo:
        return None
    buyers = frozenset(name.casefold() for name in (fields['lead'], fields['partner']) if name)
    return Bid(buyers, fields['target'].casefold(), fields['round'].lower(),
               fields['amount'], when, row['fetched_at'])


def same_raise(a, b):
    return bool(a and b and a.batch == b.batch and a.target == b.target and a.round == b.round
                and a.published.date() == b.published.date()
                and abs(a.published - b.published) <= timedelta(hours=1)
                and (a.buyers < b.buyers or b.buyers < a.buyers)
                and (not a.amount or not b.amount or a.amount == b.amount))


def prefer_joint(rows):
    """Swap only two matching public jobs, leaving every other slot untouched."""
    bids = {i: bid(r) for i, r in enumerate(rows) if r['scope'] == 'universe'
            and not r.get('signal_id') and not r.get('thesis') and 'bid' in (r.get('title') or '').lower()}
    for i, item in bids.items():
        if not item or len(item.buyers) != 1:
            continue
        peers = [j for j, other in bids.items() if same_raise(item, other)]
        if len(peers) == 1 and peers[0] > i:
            j = peers[0]
            if rows[i]['verified_tickers_json'] == rows[j]['verified_tickers_json']:
                rows[i], rows[j] = rows[j], rows[i]
                bids[i], bids[j] = bids[j], bids[i]
    return rows
