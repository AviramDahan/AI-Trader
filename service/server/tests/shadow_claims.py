"""Offline only. Consume a previously published first page, never fetch or dispatch."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
import re

from shadow_batch import Input, Sample

NUM = r'([1-9]\d{0,2}(?:,\d{3})+)'


def parse_page(text, day, received):
    eastern = ZoneInfo('America/New_York')
    release = datetime.combine(day, time(8, 30), eastern)
    if received.utcoffset() is None or received < release or received.astimezone(eastern).date() != day:
        raise ValueError('outside published day')
    text = ' '.join(text.split())
    header = (r'EMBARGOED UNTIL 8:30 A\.M\. \(Eastern\) ' + day.strftime('%A, %B ') +
              str(day.day) + day.strftime(', %Y') +
              ' UNEMPLOYMENT INSURANCE WEEKLY CLAIMS SEASONALLY ADJUSTED DATA ')
    if text.count('EMBARGOED UNTIL') != 1 or not (m := re.search(header, text)):
        raise ValueError('unconfirmed publication')
    section = text[m.end():].split('UNADJUSTED DATA')[0]
    week = day - timedelta(days=(day.weekday()-5) % 7 or 7)
    facts = {}

    def count(s):
        return int(s.replace(',', ''))

    for name, phrase in (
        ('initial', 'In the week ending DATE, the advance figure for seasonally adjusted initial claims was '),
        ('continuing', 'The advance number for seasonally adjusted insured unemployment during the week ending DATE was '),
    ):
        stamp = week.strftime('%B ') + str(week.day)
        marker = phrase.split('seasonally adjusted ')[1].split('DATE')[0]
        if section.count('seasonally adjusted ' + marker) != 1:
            raise ValueError('missing or ambiguous series')
        pattern = (phrase.replace('DATE', stamp) + NUM + r", an? (increase|decrease) of " + NUM +
                   r" from the previous week's (revised|unrevised) level(?: of " + NUM + r")?\.")
        if not (found := re.search(pattern, section)):
            raise ValueError('incomplete comparison')
        value, move, delta, revision, previous = found.groups()
        old = None
        if revision == 'revised':
            change = re.match(r" The previous week's level was revised (up|down) by " + NUM +
                              ' from ' + NUM + ' to ' + NUM + r'\.', section[found.end():])
            if previous or not change:
                raise ValueError('ambiguous revision')
            direction, size, old, previous = change.groups()
            old = count(old)
            if old + (1 if direction == 'up' else -1)*count(size) != count(previous):
                raise ValueError('revision mismatch')
        if not previous or count(previous)+(1 if move == 'increase' else -1)*count(delta) != count(value):
            raise ValueError('delta mismatch')
        facts[name] = dict(week=week.isoformat(), actual=count(value), previous=count(previous),
                           revised_from=old, seasonally_adjusted=True)
        week -= timedelta(days=7)
    return release.astimezone(timezone.utc).isoformat(), facts


def observations(text, day, received, digest, url):
    if url not in ('https://www.dol.gov/ui/data.pdf', day.strftime('https://oui.doleta.gov/press/%Y/%m%d%y.pdf')):
        raise ValueError('unexpected provenance')
    if not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('missing document hash')
    published, facts = parse_page(text, day, received)
    rows = []
    if received - datetime.fromisoformat(published) > timedelta(seconds=90):
        return facts, rows
    for series, f in facts.items():
        line = (f"US {series.upper()} JOBLESS CLAIMS ACTUAL {f['actual']} "
                f"(PREVIOUS {f['previous']})")
        sample = Sample(f'dol-{digest}-{series}', 'observed', line, published=published,
                        provider='dol_eta', url=url,
                        original_publisher='US Department of Labor')
        rows.append(Input(sample, received.isoformat(), event_at=published))
    return facts, rows


def reading(line):
    from decimal import Decimal
    match = re.fullmatch(
        r'US (INITIAL|CONTINUED|CONTINUING) JOBLESS CLAIMS ACTUAL ([\d.]+[KM]?) '
        r'\((?:FORECAST (-|[\d.]+[KM]?), )?PREVIOUS ([\d.]+[KM]?)\)(?: \$MACRO(?:\|FJ)?)?', line, re.I)
    if not match:
        return
    series, actual, forecast, prior = match.groups()
    values = []
    for raw in (actual, prior, forecast):
        if raw in (None, '-'):
            values.append(None)
            continue
        if not re.fullmatch(r'[1-9]\d{0,8}(?:\.\d{1,6})?[KM]?', raw.upper()):
            return
        n = Decimal(raw.upper().rstrip('KM')) * {'K':1000, 'M':1000000}.get(raw[-1].upper(), 1)
        if n != int(n):
            return
        values.append(int(n))
    return ('weekly_claims', 'initial' if series.upper() == 'INITIAL' else 'continuing'), 'index', tuple(values)
