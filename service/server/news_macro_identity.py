"""Conservative receipt identities for complete, single-series releases only."""
import re
from decimal import Decimal

from news_macro_routing import _PERIOD, _PREFIX

_REGIONS = {
    'de': ('Germany', 'German'), 'fr': ('France', 'French'), 'it': ('Italy', 'Italian'),
    'ch': ('Switzerland', 'Swiss'), 'ca': ('Canada', 'Canadian'), 'au': ('Australia', 'Australian'),
    'nl': ('Netherlands', 'Dutch'), 'se': ('Sweden', 'Swedish'), 'nz': ('New Zealand', 'NZ'),
    'za': ('South Africa', 'South African'), 'jp': ('Japan', 'Japanese'),
    'ea': ('Eurozone', 'Euro Area', 'Euro Zone'), 'us': ('US', 'U.S.', 'United States'),
}
_REGION = {name.lower(): region for region, names in _REGIONS.items() for name in names}
_AREA = '|'.join(map(re.escape, _REGION))
_FIGURE = r'[+-]?\d{1,9}(?:\.\d{1,6})?\s*(?:%|B|M|K)'
_PRINT = re.compile(
    rf'(?P<area>{_AREA})[: ]+(?:(?P<lead>{_PERIOD})\.? )?'
    r'(?P<series>(?:core |headline )?(?:PPI|CPI|HICP)|trade balance|unemployment rate|retail sales)'
    r'(?: \(?(?P<basis>YoY|Y/Y|MoM|M/M|SA|NSA)\)?)?'
    rf'(?: (?P<month>{_PERIOD})\.?)?(?: (?P<year>20\d{{2}}))?[: ]+(?:actual[: ]+)?'
    rf'(?P<actual>{_FIGURE})(?: \((?:(?:forecast|est\.?)[: ]+(?P<forecast>{_FIGURE}|-)[,;] )?'
    rf'(?:prev(?:ious)?\.?|prior)[: ]+(?P<prior>{_FIGURE})\))?', re.I)

# Same survey + annual season + market + direction + growth rate. A richer
# lead can cover a bare follow-up, but never discard extra explanatory text.
_SURVEY = re.compile(
    r'(?:(?P<lead>[a-z][\w.-]+ SpendingPulse): )?(?:US|U\.S\.|United States) holiday retail sales '
    r'(?P<change>rise|rose|increase|increased|fall|fell|drop|dropped) (?:by )?(?P<rate>\d+(?:\.\d+)?)%'
    r'(?:, says (?P<tail>[a-z][\w.-]+ SpendingPulse)|(?P<detail>, (?:fueled|driven) by [a-z -]{1,90}))?', re.I)


def release_key(title, publication_year):
    title = _PREFIX.sub('', ' '.join(title.split())).replace('−', '-')
    title = re.sub(r'(?: \$MACRO)?(?:\|FJ)?\.?$', '', title)
    if match := _SURVEY.fullmatch(title):
        if bool(match['lead']) == bool(match['tail']):
            return None
        direction = 'up' if match['change'].lower() in ('rise', 'rose', 'increase', 'increased') else 'down'
        return ('us-holiday', (match['lead'] or match['tail']).lower(), publication_year,
                direction, str(Decimal(match['rate']).normalize()), match['detail'] or '')
    match = _PRINT.fullmatch(title)
    if not match or bool(match['lead']) == bool(match['month']):
        return None
    month = (match['lead'] or match['month'])[:3].lower()
    basis = (match['basis'] or '').lower().replace('/', 'o')
    figures = tuple(str(Decimal(value[:-1]).normalize()) + value[-1].upper()
                    if value and value != '-' else value
                    for value in (match['actual'], match['forecast'], match['prior']))
    return ('wire', _REGION[match['area'].lower()], match['series'].lower(), basis,
            month, match['year'] or '', figures, '')
