"""Consolidate a Swiss government GDP flash with a richer, admitted wire.

Retain the full post's own text, version and delivery key. A forecast is not a
measured actual, and rebuilding the release from numbers would lose its risks.
"""
import re
from typing import NamedTuple

from news_analyst_routing import CONTROLS
from news_macro_release_groups import COLLECT_FOR
from news_quality import source_facts


_RATE = r'[+-]?[0-9]{1,2}(?:\.[0-9]{1,4})?%'
_GROWTH = r'(?:real )?GDP \(sports? events? adj(?:usted)?\.?\) growth (?:at |of )?'
_LEAD = re.compile(
    rf'Swiss Government:? sees (20[0-9]{{2}}) {_GROWTH}({_RATE}) '
    rf'\(prev(?:ious)?\.? forecast(?: was|:)? ({_RATE})\)\.?(?: *\|FJ)?', re.I)
_MORE = re.compile(rf'[-•] sees (20[0-9]{{2}}) {_GROWTH}{_RATE}(?: |$)', re.I)
_CORRECTION = re.compile(r'\b(?:correct\w*|revis\w*|retract\w*|withdraw\w*)\b', re.I)
_PERCENTAGES = re.compile(r'[+-]?[0-9]+(?:\.[0-9]+)?%')
_YEARS = re.compile(r'[0-9]{4}')


class _Forecast(NamedTuple):
    lead: tuple
    detailed: bool


def _forecast(row, message):
    """Use retained facts for identity. Require visible coverage as well."""
    title = (row.get('title') or '').replace('−', '-')
    lead = _LEAD.fullmatch(title)
    if not lead:
        return None
    excerpt = source_facts(row)['source_excerpt'].replace('−', '-')
    body = ' '.join(excerpt.split())
    if len(excerpt) >= 2000 or not body.startswith(title) or _CORRECTION.search(body):
        return None
    extra = re.sub(r' *\(@[a-zA-Z0-9_]+\)$', '', body[len(title):]).strip()
    if extra:
        more = _MORE.match(extra)
        if not more or int(more[1]) != int(lead[1]) + 1:
            return None  # Not a second annual GDP projection, e.g. a risk-only update.

    shown = CONTROLS.sub('', message).replace('−', '-')
    first = re.split(r'[\n•]', shown, maxsplit=1)[0]
    if ((not extra and first != shown) or not re.search(r'ממשלת שו{1,2}י{1,2}ץ', first)
            or not re.search(r'(?:מתוא[םמ]|בניכוי).{0,18}ספורט', first)
            or re.search(r'ללא|לא מתוא|נומינלי|תיקון|מתוק[ןנ]', first)
            or not re.search(r'תוצר|תמ["״]ג|GDP', first) or 'קודמ' not in first
            or _YEARS.findall(first) != [lead[1]] or _PERCENTAGES.findall(first) != list(lead.groups()[1:])
            or _YEARS.findall(shown) != _YEARS.findall(title + extra)
            or _PERCENTAGES.findall(shown) != _PERCENTAGES.findall(title + extra)):
        return None
    return _Forecast(lead.groups(), bool(extra))


def coalesce(cur, row, key, message, now):
    """Retire only an unattempted flash, after both direct enqueues succeeded."""
    from news_pipeline import _published_time, _z

    current = _forecast(row, message)
    if not current or not (published := _published_time(row['published_at'])):
        return True
    # Only the matching source version is eligible. A digest member, retry,
    # claimed send or old version is not a direct, untouched pending notice.
    pending = cur.execute("""SELECT n.title,n.source_facts_json,n.published_at,o.dedupe_key,o.message
        FROM scanner_news n JOIN scanner_telegram_outbox o
          ON o.dedupe_key='market-news:' || CAST(n.id AS TEXT) || ':' || n.content_hash
        WHERE n.provider='telegram_channels' AND n.scope='market' AND n.source_kind='telegram_post'
          AND n.published_at BETWEEN ? AND ?
          AND o.event_type='market_news' AND o.status='pending' AND o.attempts=0
        ORDER BY o.id DESC LIMIT 80""",
        (_z(published - COLLECT_FOR), _z(published + COLLECT_FOR))).fetchall()
    if not pending or pending[0]['dedupe_key'] != key or pending[0]['message'] != message:
        return True
    for item in pending[1:]:
        other = _forecast(dict(item), item['message'])
        if (not other or not (stamp := _published_time(item['published_at']))
                or abs(stamp - published) > COLLECT_FOR):
            continue
        if current.lead != other.lead or current.detailed == other.detailed:
            break  # Do not skip over changed figures or absorb a second outlook.
        flash, full = (item, pending[0]) if current.detailed else (pending[0], item)
        cur.execute("""UPDATE scanner_telegram_outbox SET status='cancelled',
                       last_error='covered_by_swiss_government_forecast'
            WHERE dedupe_key=? AND status='pending' AND attempts=0 AND message=?
            AND EXISTS (SELECT 1 FROM scanner_telegram_outbox
                        WHERE dedupe_key=? AND status='pending' AND attempts=0 AND message=?)""",
                    (flash['dedupe_key'], flash['message'], full['dedupe_key'], full['message']))
        if cur.rowcount:
            return current.detailed
        break
    # Either wire can arrive first. Never extend the first post's deadline.
    cur.execute("""UPDATE scanner_telegram_outbox SET next_attempt_at=?
        WHERE dedupe_key=? AND status='pending' AND attempts=0 AND message=?""",
                (_z(now + COLLECT_FOR), key, message))
    return True
