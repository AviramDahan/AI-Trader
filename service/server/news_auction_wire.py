"""Complete US Treasury result wires only. No inferred dates or figures."""
from datetime import date
import re

_VALUE = r'-?\d+(?:\.\d+)?%?'
_RESULT = re.compile(
    rf'US (?:Treasury )?([1-9]\d?)[ -](WEEK|MONTH|YEAR) (BILL|NOTE|BOND) '
    rf'(HIGH YIELD|BID-TO-COVER) ACTUAL ({_VALUE}) '
    rf'\(FORECAST (-|{_VALUE}), PREVIOUS (-|{_VALUE})\)'
    r'(?: OFFERED \$(\d+(?:\.\d+)?) (MLN|BLN))?'
    r'(?: AUCTION DATE (\d{4}-\d{2}-\d{2}))?(?: \$MACRO)?(?:\|FJ)?', re.I)
_UNIT = {'WEEK': 'שבועות', 'MONTH': 'חודשים', 'YEAR': 'שנים'}
_TYPE = {'BILL': 'שטר אוצר', 'NOTE': 'אג״ח', 'BOND': 'אג״ח ארוכה'}


def auction_copy(facts):
    title, excerpt = facts['title'].strip(), facts['source_excerpt']
    lines = (excerpt.strip() or title).splitlines()
    if not 1 <= len(lines) <= 4 or lines[0] != title or len(excerpt) >= 2000:
        return None
    seen = set()
    results = []
    for line in lines:
        match = _RESULT.fullmatch(line.upper())
        if not match:
            return None
        term, unit, issue, metric, actual, forecast, previous, amount, scale, day = match.groups()
        key = term, unit, issue, metric
        if key in seen or (issue == 'BILL') != (unit != 'YEAR'):
            return None
        seen.add(key)
        rate = metric == 'HIGH YIELD'
        values = [v for v in (actual, forecast, previous) if v != '-']
        if any(v.endswith('%') != rate or (not rate and v.startswith('-')) for v in values):
            return None
        label = 'תשואה מרבית' if rate else 'יחס ביקוש להיצע'
        text = f'{_TYPE[issue]} ל־{term} {_UNIT[unit]}: {label} {actual}'
        if forecast != '-':
            text += f', צפי {forecast}'
        if previous != '-':
            text += f', קודם {previous}'
        if amount:
            size = 'מיליון' if scale == 'MLN' else 'מיליארד'
            text += f', הוצעו {amount} {size} דולר'
        if day:
            try:
                date.fromisoformat(day)
            except ValueError:
                return None
            text += f', תאריך המכרז {day}'
        results.append(text)
    return 'מכרזי האוצר בארה״ב · ' + ' · '.join(results)
