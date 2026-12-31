"""Keep the measured series, reference period and adjustment independent."""
import re
from decimal import Decimal
from functools import lru_cache

_SERIES = {
    'output of the national economy': 'תפוקת המשק',
    'national economy output': 'תפוקת המשק',
    'industrial production': 'הייצור התעשייתי',
    'gross domestic product': 'התוצר המקומי הגולמי',
    'gdp': 'התוצר המקומי הגולמי',
}
_MONTHS = 'ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר'.split()
_ABBR = 'jan feb mar apr may jun jul aug sep oct nov dec'.split()
_BASIS = r'(?:year[- ]on[- ]year|year[- ]over[- ]year|yoy|y/y|month[- ]on[- ]month|mom|m/m)'
_ADJ = r'(?:working[- ]days?[- ]adjusted|adjusted for working days|seasonally adjusted)'
_DOWN = {'fell', 'down', 'decreased', 'declined', 'dropped'}


@lru_cache(maxsize=1)
def _pattern():
    from news_macro_routing import _AREA_NAME, _WIRE_MONTH
    return re.compile(
        rf"(?:(?P<area>{_AREA_NAME})[:,]? )?(?:(?P<adj>{_ADJ}) )?"
        rf"(?P<series>{'|'.join(_SERIES)})(?: \((?P<after>{_ADJ})\))?"
        rf"(?: (?P<pre>{_BASIS}))?(?: (?P<early>{_WIRE_MONTH}))?[:]? "
        rf"(?:(?P<verb>grew|rose|increased|up|fell|down|decreased|declined|dropped)(?: by)? |actual )?"
        rf"(?P<sign>[+−-]?)(?P<number>\d{{1,4}}(?:\.\d+)?)%"
        rf"(?: (?P<mid>{_BASIS}))?(?: (?:in )?(?P<month>{_WIRE_MONTH}))?"
        rf"(?: (?P<end>{_BASIS}))?(?:,? (?P<tail>{_ADJ}))?\.?(?: \$MACRO)?(?:\|FJ)?", re.I)


def output_copy(facts):
    title = ' '.join(facts['title'].split())
    body = ' '.join(facts['source_excerpt'].split())
    if body not in ('', title) or len(title)>300:
        return None
    m = _pattern().fullmatch(title)
    if not m:
        return None
    basis = [m[k] for k in ('pre','mid','end') if m[k]]
    adj = [m[k] for k in ('adj','after','tail') if m[k]]
    if len(basis)!=1 or len(adj)>1 or bool(m['early']) == bool(m['month']):
        return None
    month, *year = (m['early'] or m['month']).split()
    period = ' '.join([_MONTHS[_ABBR.index(month[:3].lower())], *year])
    annual = basis[0].lower().startswith('y')
    comparison = 'לעומת החודש המקביל אשתקד' if annual else 'לעומת החודש הקודם'
    metric = _SERIES[m['series'].lower()]
    adjustment = ''
    if adj:
        adjustment = ' (בניכוי עונתיות)' if adj[0].lower().startswith('season') else ' (בניכוי השפעת מספר ימי העבודה)'
    verb = (m['verb'] or '').lower()
    number = m['number']
    if not Decimal(number):
        if verb:
            return None
        direction = '0%' if number == '0' else number+'%'
    else:
        negative = m['sign'] in ('-', '−')
        if verb and m['sign'] and (verb in _DOWN) != negative:
            return None
        direction = ('ירידה' if (verb in _DOWN or negative) else 'עלייה') + ' של ' + number + '%'
    area = (m['area'] or '').removesuffix("'s").removesuffix('’s')
    return (area+' · ' if area else '') + f'{metric}{adjustment} ב{period} · {direction} {comparison}'
