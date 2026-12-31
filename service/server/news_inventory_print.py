"""Standalone petroleum inventory *changes*. Levels and projections stay separate."""
from decimal import Decimal
import re

_VOLUME = r'[+−-]?\d{1,4}(?:\.\d{1,6})? *(?:[MK]|(?:million|thousand) barrels?)'
_PRINT = re.compile(
    r'(?:(?:🇺🇸|❗) *)?(?:U\.?S\.?:? )?EIA:? (?:weekly )?'
    r'(?P<series>(?:commercial )?crude(?: oil)?(?: cushing)?|cushing crude(?: oil)?|'
    r'gasoline|distillates?(?: fuel(?: oil)?)?) (?:inventories|stocks)(?: change)?'
    rf'(?::? actual:? | change: )(?P<actual>{_VOLUME})'
    rf'(?: \((?:(?:forecast|est\.?) (?P<forecast>{_VOLUME}|[-–—])[,;] )?'
    rf'(?:prev(?:ious)?\.?|prior) (?P<prior>{_VOLUME})\))?(?: \$MACRO)?(?:\|FJ)?', re.I)
_NAMES = {'crude': 'הנפט הגולמי', 'commercial': 'הנפט הגולמי המסחרי',
          'cushing': 'הנפט הגולמי בקושינג', 'gasoline': 'הבנזין', 'distillate': 'התזקיקים'}


def inventory_print(title, excerpt=''):
    title = ' '.join(title.split())
    if ' '.join(excerpt.split()) not in ('', title):
        return None
    m = _PRINT.fullmatch(title)
    if not m:
        return None
    # Unsigned stock totals are not a reported increase. Require a signed
    # print or an explicit change label before assigning a direction.
    if not re.search(r'\bchange\b', title, re.I) and any(
            m[k] and m[k] not in '-–—' and not m[k].startswith(('+','-','−'))
            for k in ('actual','forecast','prior')):
        return None
    series = m['series'].lower()
    kind = next(k for k in ('cushing','commercial','gasoline','distillate','crude') if k in series)
    fields = {}
    for field in ('actual','forecast','prior'):
        if not m[field] or m[field] in '-–—':
            continue
        number, unit = re.fullmatch(r'([+-]?[\d.]+) *(.*)',m[field].replace('−','-')).groups()
        thousands = unit.lower().startswith(('k','thousand'))
        volume = Decimal(number) * (1000 if thousands else 1000000)
        fields[field] = (volume, number.lstrip('+-'), 'אלף' if thousands else 'מיליון')
    return kind, fields


def inventory_copy(title, excerpt):
    parsed = inventory_print(title, excerpt)
    if not parsed:
        return None
    kind, fields = parsed
    parts = []
    for key, label in (('actual','בפועל'),('forecast','תחזית במקור'),('prior','שינוי קודם')):
        if key in fields:
            value, amount, unit = fields[key]
            direction = 'עלייה של' if value > 0 else 'ירידה של' if value < 0 else 'ללא שינוי,'
            parts.append(f'{label} — {direction} {amount} {unit} חביות')
    return f'EIA · השינוי במלאי {_NAMES[kind]} בארה״ב: ' + ', '.join(parts)


def inventory_identity(facts):
    parsed = inventory_print(facts['title'], facts.get('source_excerpt') or '')
    if not parsed:
        return None
    series, fields = parsed
    # The forecast belongs to the wire. Preserve actual and prior revisions
    # and never infer equivalence with a different product or location.
    return ('inventory', series, *(str(fields[k][0].normalize()) if k in fields else ''
                                    for k in ('actual', 'prior')))


# Attributed narrative releases are not wire templates. Preserve the whole
# text for translation. A level, reference week and analyst expectation each
# have a different role from the agency's observed change.
_N = r'(?:[1-9]\d{0,2}(?:,\d{3})+|\d{1,6})(?:\.\d{1,6})?'
_SERIES = r'(?:commercial )?crude(?: oil)?|gasoline|distillates?(?: fuel(?: oil)?)?'
_AGENCY = r'(?:EIA|Energy Information Administration)'
_PROSE = re.compile(
    rf'(?:U\.?S\.? )?(?P<series>{_SERIES}) (?:inventories|stocks|stockpiles)'
    r'(?: at the (?P<hub>[a-z]+(?: [a-z]+){0,2})(?:, (?P<state>[a-z]+(?: [a-z]+)?),)? delivery hub)?'
    r'(?:, which include [a-z -]{2,26} and [a-z -]{2,26},)? '
    rf'(?P<verb>rose|increased|grew|fell|declined|dropped|decreased) by '
    rf'(?P<change>{_N}(?: million| thousand)?) barrels'
    r'(?: (?P<relative>in the week|last week))?'
    rf'(?: to (?P<level>{_N}(?: million| thousand)?) barrels)?'
    r'(?: (?P<after_period>last week|in the week)| (?:in |for )?the week (?:ended|ending) '
    r'(?P<week>[a-z]{3,9}\.? \d{1,2}(?:, \d{4})?))?'
    rf'(?:, (?:versus|in line with) expectations for (?:a |an )?(?P<estimate>{_N}(?: million| thousand)?)[ -]barrel '
    rf'(?P<move>rise|build|draw|drop|decline))?, (?:the )?{_AGENCY} (?:said|reported|data showed)'
    rf"(?:, compared with analysts[’'] expectations(?: in a (?P<poll>[a-z.-]+) poll)? for "
    rf"(?:a |an )?(?P<forecast>{_N}(?: million| thousand)?)[ -]barrel (?P<direction>rise|build|draw|decline))?\.?", re.I)


def narrative_inventory(text):
    if len(text)>480:
        return None
    m = _PROSE.fullmatch(' '.join(text.strip('\u200b ').split()))
    if not m or re.search(r'\b(?:not|no|except|excluding|may(?! \d)|would|could|never|without)\b',text,re.I):
        return None
    if (m['week'] or m['after_period']) and m['relative']:
        return None
    if m['week']:
        from news_event_timing import _date
        from datetime import date
        if not _date(m['week'], date(2000, 1, 1)):
            return None
    def barrels(field):
        number, *scale = m[field].lower().split()
        return Decimal(number.replace(',', '')) * ({'million':1000000,'thousand':1000}[scale[0]] if scale else 1)
    delta = barrels('change')
    if delta <= 0:
        return None
    if m['verb'].lower() in ('fell','declined','dropped','decreased'):
        delta = -delta
    level = barrels('level') if m['level'] else None
    if level is not None and level < delta:
        return None
    forecast = None
    if m['forecast'] and m['estimate']:
        return None
    if m['forecast'] or m['estimate']:
        direction = (m['direction'] or m['move']).lower()
        forecast = barrels('forecast' if m['forecast'] else 'estimate') * (-1 if direction in ('draw','drop','decline') else 1)
    series = m['series'].lower()
    kind = next(k for k in ('commercial','gasoline','distillate','crude') if k in series)
    if m['hub']:
        location = m['hub'].casefold()
        # Keep delivery locations separate from national observations.
        if kind == 'crude' and location == 'cushing' and (m['state'] or '').lower() in ('','oklahoma'):
            kind = 'cushing'
        else:
            kind = ':'.join((kind, location, (m['state'] or '').casefold()))
    return dict(series=kind, delta_barrels=delta, level_barrels=level,
                reference_week=m['week'], forecast_barrels=forecast, poll=m['poll'])


def invalid_inventory_context(text, published):
    """Reject recognized but inconsistent statements even when parsing failed."""
    if len(text)>480 or not _PROSE.fullmatch(' '.join(text.strip('\u200b ').split())):
        return False
    evidence = narrative_inventory(text)
    if not evidence:
        return True
    if not evidence['reference_week']:
        return False
    if not published:
        return True
    from news_event_timing import _date
    week = _date(evidence['reference_week'], published)
    return not week or not 0 <= (published-week).days <= 7
