"""Group attributed central-bank remarks and identify repeated GDP forecasts."""
import re
from decimal import Decimal
from typing import NamedTuple

from news_events.macro_rules import _RATE_CENTRAL_BANK, _RELEASE_NUMBER, reported_rate_decision
from news_quality import source_facts

_ATTRIBUTION = re.compile(
    rf'^\s*(?P<bank>RBI|RBA|RBNZ|BOC|BOJ|SNB|{_RATE_CENTRAL_BANK})(?:[’\x27]s)?\s+'
    r'(?:chief|governor|president|chair(?:man|woman)?)(?:\s+(?P<speaker>[A-Za-z.-]+'
    r'(?:\s+[A-Za-z.-]+){0,2}))?\s*:\s*(?P<body>.+?)\s*(?:\|FJ)?\s*$', re.I)
_BANKS = {
    'rbi': 'reserve bank of india', 'rba': 'reserve bank of australia',
    'rbnz': 'reserve bank of new zealand', 'boc': 'bank of canada', 'boj': 'bank of japan',
    'snb': 'swiss national bank', 'boe': 'bank of england', 'fed': 'federal reserve',
    'ecb': 'european central bank', 'pboc': "people's bank of china",
}
_BANK_LABELS = {
    'reserve bank of india': 'הבנק המרכזי של הודו',
    'reserve bank of australia': 'הבנק המרכזי של אוסטרליה',
    'reserve bank of new zealand': 'הבנק המרכזי של ניו זילנד',
    'bank of england': 'הבנק המרכזי של בריטניה',
    'european central bank': 'הבנק המרכזי האירופי',
    'federal reserve': 'הפדרל ריזרב',
    'bank of japan': 'הבנק המרכזי של יפן',
    'bank of canada': 'הבנק המרכזי של קנדה',
    'bank of israel': 'בנק ישראל',
}
_RATE = r'(?:(?:key|policy|benchmark)(?: interest)?|interest|cash|repo|bank) rate'
_ACTUAL_RATE = re.compile(
    rf'\b(?:{_RATE}\b.{{0,35}}\b(?:raised|lowered|hiked|cut|held|unchanged)|'
    rf'(?:raises?|raised|hikes?|hiked|cuts?|lower(?:s|ed)|holds?|held|keeps?|kept)\b'
    rf'.{{0,25}}\b{_RATE})\b'
    r'|^\s*(?:raises?|raised|hikes?|hiked|cuts?|lowers?|lowered|holds?|held|keeps?|kept)\s+'
    r'(?:(?:its|the)\s+)?rates?\s+(?:by|to|at|unchanged)\b', re.I)
_PERIOD = r'(?P<period>(?:Q[1-4]\s+)?FY(?:\d{4}|\d{2}))'
_GDP = r'(?:real\s+)?GDP\s+(?:growth|expansion)'
_VALUE = rf'(?P<value>{_RELEASE_NUMBER})%'
_GDP_FORECASTS = (
    re.compile(rf'{_GDP}\s+(?:upgraded|downgraded|revised|raised|cut)\s+to\s+{_VALUE}\s+for\s+{_PERIOD}', re.I),
    re.compile(rf'{_PERIOD}\s+{_GDP}\s+(?:projected|estimated|forecast)\s+at\s+{_VALUE}'
               rf'(?:\s*\((?:prior|previous)\s+(?P<prior>{_RELEASE_NUMBER})%\)'
               rf'|,?\s+(?:up\s+|down\s+)?from\s+(?P<from_value>{_RELEASE_NUMBER})%(?:\s+previously)?)?', re.I),
)


class Projection(NamedTuple):
    period: str
    value: Decimal
    prior: Decimal | None

    def hebrew(self):
        previous = f' (תחזית קודמת {self.prior}%)' if self.prior is not None else ''
        return f'תחזית צמיחת התמ״ג ל־{self.period} עומדת על {self.value}%{previous}'


def briefing_key(title):
    match = _ATTRIBUTION.fullmatch(title)
    if not match or _ACTUAL_RATE.search(match['body']) or reported_rate_decision(match['bank'] + ' ' + match['body']):
        return ''
    bank = match['bank'].casefold().replace('’', "'")
    return _BANKS.get(bank, bank) + ':' + (match['speaker'] or '').casefold()


def briefing_label(key):
    bank = key.partition(':')[0]
    return _BANK_LABELS.get(bank, bank.title())


def projection(row):
    facts = source_facts(row)
    original = facts['title']
    excerpt = facts['source_excerpt']
    if excerpt and ' '.join(excerpt.split()).casefold() != ' '.join(original.split()).casefold():
        return None
    attribution = _ATTRIBUTION.fullmatch(original)
    if attribution:
        for pattern in _GDP_FORECASTS:
            if found := pattern.fullmatch(attribution['body'].rstrip('.')):
                fields = found.groupdict()
                previous = fields.get('prior') or fields.get('from_value')
                period = ' '.join(fields['period'].upper().split())
                return Projection(period, Decimal(fields['value']), Decimal(previous) if previous else None)
    return None


def distinct_members(candidates, published):
    """Keep different fiscal periods, figures and corrections."""
    seen = {(story.headline, story.passages) for story, _ in published}
    known = {story.projection for story, _ in published if story.projection}
    richer = {(fact.period, fact.value) for fact in known
              | {story.projection for story, _ in candidates if story.projection} if fact.prior is not None}
    for story, article in candidates:
        shape = (story.headline, story.passages)
        fact = story.projection
        if shape in seen or fact in known or (fact and fact.prior is None and (fact.period, fact.value) in richer):
            continue
        seen.add(shape)
        if fact:
            known.add(fact)
        yield article
