"""Guard the Hebrew label of standalone South African producer-price prints."""
import re
from decimal import Decimal

from news_analyst_routing import CONTROLS
from news_macro_bulletins import INDICATORS, VALUES


# Recognize the wire here only: adding a country to the bulletin parser would
# also change cross-source suppression and notice grouping.
_LINE = re.compile(
    r'(?:[❗‼*•-] *)?(?:🇿🇦 *)?(?P<country>South Africa(?:n)?:? )?'
    r'(?P<indicator>[CP]PI|(?:Consumer|Producer) Price Index(?: \([CP]PI\))?) '
    r'(?P<interval>\(M/M\)|\(Y/Y\)|MOM|YOY)'
    r'(?: (?P<month>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec))?'
    rf'(?: *: *| ACTUAL ){VALUES}(?: \$MACRO\|FJ)?', re.I)
_CONSUMER_PPI = re.compile(r'\bמדד[ \t]+ה?מחירים[ \t]+לצרכ(?:ן|נים)(?=[ \t]*\([ \t]*PPI[ \t]*\))', re.I)
_PERCENT = re.compile(r'(?<![\d.,+-])([+-]?\d+(?:\.\d+)?)%(-?)')


def _line(text):
    return _LINE.fullmatch(' '.join(str(text or '').replace('\ufe0f', '').replace('−', '-').split()))


def contradictory_ppi_label(title, text):
    """Catch contradictory copy even on a cached or already queued notice."""
    if 'PPI' not in text.upper() or not _CONSUMER_PPI.search(CONTROLS.sub('', text)):
        return False
    lead = _line(title)
    return bool(lead and lead['country'])


def _source_values(title, excerpt):
    lead = _line(title)
    if not lead or not lead['country'] or len(excerpt) >= 2000:
        return ()
    lines = [line for line in excerpt.splitlines() if line.strip()]
    if lines and re.fullmatch(r'\(@[A-Za-z0-9_]+\)', lines[-1].strip()):
        lines.pop()
    if lines and (first := _line(lines[0])) and first.groups() == lead.groups():
        lines.pop(0)
    if len(lines) > 1:
        return ()
    prints = [lead]
    if lines:
        second = _line(lines[0])
        if not second or (second['month'] and second['month'].lower() != (lead['month'] or '').lower()):
            return ()
        prints.append(second)
    if any(m['indicator'].upper() not in {'PPI', 'PRODUCER PRICE INDEX', 'PRODUCER PRICE INDEX (PPI)'}
           for m in prints):
        return ()
    if len({m['interval'].strip('()').upper().replace('/', 'O') for m in prints}) != len(prints):
        return ()
    return tuple(Decimal(m[k]) for m in prints for k in ('actual', 'forecast', 'previous'))


def repair_ppi_label(facts, draft):
    """Change only the contradictory Hebrew noun, never a figure or the source."""
    keys = ('title_he', 'summary_he')
    if not isinstance(draft, dict) or not all(isinstance(draft.get(k), str) for k in keys):
        return
    shown = '\n'.join(draft[k] for k in keys)
    if not contradictory_ppi_label(facts['title'], shown):
        return
    shown = CONTROLS.sub('', shown)
    expected = _source_values(facts['title'], facts['source_excerpt'])
    # Telegram drafts may spell a negative percentage as either -0.2% or 0.2%-.
    values = _PERCENT.findall(shown.replace('−', '-'))
    if (not expected or re.search(r'\bCPI\b', shown, re.I)
            or any(suffix and number.startswith(('+', '-')) for number, suffix in values)
            or tuple(Decimal(suffix + number) for number, suffix in values) != expected):
        raise ValueError('news_public_financial_term_mismatch')
    for key in keys:
        draft[key] = _CONSUMER_PPI.sub(INDICATORS['PPI'], CONTROLS.sub('', draft[key]))
