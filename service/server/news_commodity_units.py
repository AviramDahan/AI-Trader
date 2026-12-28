"""Preserve explicit USD prices per physical unit, independently of routing."""
import re
from decimal import Decimal

from news_analyst_routing import CONTROLS

_UNITS = {
    'חבית': ('barrel', 'bbl'),
    'גלון': ('gallon', 'gal'),
    'MMBtu': ('mmbtu', 'million btu'),
    'אונקיה': ('oz', 'ounce'),
    'אונקיית טרוי': ('troy ounce', 'troy oz'),
    'בושל': ('bushel', 'bu'),
    'ליברה': ('pound', 'lb'),
    'טונה מטרית': ('metric ton', 'tonne'),
}
_NAMES = {alias.casefold(): unit for unit, aliases in _UNITS.items() for alias in (*aliases, unit)}
_EN = '|'.join(alias for aliases in _UNITS.values() for alias in aliases)
_ALL = '|'.join(sorted(_NAMES, key=len, reverse=True))
_NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_QUOTE = rf'(?<!\w)(?:US\$|\$|USD)\s*({_NUMBER})\s*(?:/|\b(?:per|a|an)\s+)\s*({_EN})\b'
_SOURCE = re.compile(_QUOTE, re.I)
_USD = re.compile(rf'(?:\$|USD)\s*({_NUMBER})|(?<![\d.,])({_NUMBER})\s*(?:דולר(?:ים)?|USD|\$)', re.I)
_COPY = re.compile(rf'(?:{_USD.pattern})\s*(?:/|ל[-־]?|per\s+)\s*({_ALL})\b', re.I)


def _pair(amount, unit):
    return Decimal(amount.replace(',', '')), _NAMES[unit.casefold()]


def unit_feedback(title, excerpt, text):
    """Require headline quotes and bind any extra rendered unit to a source quote."""
    required = {_pair(*m) for m in _SOURCE.findall(CONTROLS.sub('', title))}
    optional = {_pair(*m) for m in _SOURCE.findall(CONTROLS.sub('', excerpt))}
    if not (required or optional):
        return None
    text = CONTROLS.sub('', text)
    shown = {_pair(a or b, unit) for a, b, unit in _COPY.findall(text)}
    # An excerpt need not be summarized in full. When quoting one of its prices
    # preserve the associated unit, without requiring unrelated figures.
    values = {Decimal((a or b).replace(',', '')) for a, b in _USD.findall(text)}
    missing = (values & {n for n, _ in optional}) - {n for n, _ in shown}
    if missing or required - shown or shown - (required | optional):
        return ('Keep each headline USD price paired with its explicit unit. '
                'Use only source pairs: ' + ', '.join(
                    f'{n} דולר ל{unit}' for n, unit in sorted(required | optional)))
    return None


_CONTRACTS = {
    'wti crude': 'נפט גולמי WTI', 'wti crude oil': 'נפט גולמי WTI',
    'brent crude': 'נפט גולמי ברנט', 'crude oil': 'נפט גולמי',
    'diesel': 'סולר', 'gasoline': 'בנזין', 'nat gas': 'גז טבעי', 'natural gas': 'גז טבעי',
    'gold': 'זהב', 'silver': 'כסף', 'copper': 'נחושת',
}
_MONTHS = dict(zip('jan feb mar apr may jun jul aug sep oct nov dec'.split(),
                   'ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר'.split()))
_SETTLEMENT = re.compile(
    rf"(NYMEX|COMEX|ICE) ({'|'.join(_CONTRACTS)}) (?:({'|'.join(_MONTHS)})\.? )?"
    rf"futures settle at {_QUOTE}(?:, (up|down) (?:\$({_NUMBER}), )?({_NUMBER})%)?(?:\|FJ)?", re.I)


def settlement_copy(facts):
    """Render only a complete exchange settlement with no additional evidence."""
    title = facts['title'].strip()
    if facts['source_excerpt'].strip() not in ('', title):
        return None
    match = _SETTLEMENT.fullmatch(' '.join(CONTROLS.sub('', title).split()))
    if not match:
        return None
    exchange, name, month, price, unit, direction, change, percent = match.groups()
    period = f' לחודש {_MONTHS[month.lower()]}' if month else ''
    label = _NAMES[unit.casefold()]
    denominator = 'ל־MMBtu' if label == 'MMBtu' else 'ל' + label
    text = (f'{exchange.upper()} · החוזים העתידיים על {_CONTRACTS[name.lower()]}{period} '
            f'נסגרו במחיר של {price} דולר {denominator}')
    if direction:
        move = 'עלייה' if direction.lower() == 'up' else 'ירידה'
        delta = f'{change} דולר ({percent}%)' if change else f'{percent}%'
        text += f', {move} של {delta}'
    return text
