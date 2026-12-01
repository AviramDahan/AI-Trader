"""Present several relays of one measured release as one bulletin.

Identity uses a recognized release family and the reported period, when
provided. Formats without a period can meet only within one short bulletin
window. Parse only explicit values and retain conflicting figures separately.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
import re


WINDOW = timedelta(minutes=5)
COLLECT_FOR = timedelta(seconds=90)
MONTHS = dict(zip(
    'jan feb mar apr may jun jul aug sep oct nov dec'.split(),
    'ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר'.split(),
))
LABELS = {
    'jolts': 'משרות פנויות בארה״ב (JOLTS)', 'construction': 'הוצאות הבנייה בארה״ב',
    'ism': 'מדד הייצור בארה״ב (ISM)', 'ism_orders': 'הזמנות חדשות',
    'ism_employment': 'תעסוקה', 'ism_prices': 'מחירים ששולמו',
    'openings_rate': 'שיעור משרות פנויות', 'quits_level': 'התפטרויות',
    'quits_rate': 'שיעור התפטרויות', 'layoffs_level': 'פיטורים',
    'layoffs_rate': 'שיעור פיטורים', 'private': 'בנייה פרטית', 'public': 'בנייה ציבורית',
    'annualized': 'קצב שנתי בטריליוני דולר',
}
_PREFIX = r'(?:[❗‼*]\s*)?(?:BREAKING:\s*)?U\.?S\.?\s+'
_MONTH = r'Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?'
_NUMBER = r'[+-]?\d{1,5}(?:\.\d{1,6})?\s*[%M]?'
_NAMES = (
    ('jolts', r'JOLTS Job Openings'),
    ('construction', r'Construction Spending(?:\s+MOM|\s+\(M/M\))?'),
    ('ism', r'ISM Manufacturing(?: PMI)?'),
    ('ism_orders', r'ISM MFG\. New Orders Index'),
    ('ism_employment', r'ISM MFG\. Employment Index'),
    ('ism_prices', r'ISM MFG\. Prices Paid'),
)
_SOURCE_FIELDS = (
    ('ism_orders', 'New Orders'), ('ism_employment', 'Employment'), ('ism_prices', 'Prices Paid'),
    ('openings_rate', 'Job Openings Rate'), ('quits_level', 'Quits Level'), ('quits_rate', 'Quits Rate'),
    ('layoffs_level', 'Layoffs Level'), ('layoffs_rate', 'Layoffs Rate'),
)
_FIELDS = ('בפועל', 'צפי', 'קודם', 'קודם מתוקן')
_GROUP = {'jolts': 'jolts', 'construction': 'construction'}


@dataclass(frozen=True)
class Bulletin:
    family: str
    period: str
    figures: dict


def _value(text):
    return re.sub(r'\s+', '', text or '').upper().lstrip('+')


def _values(actual, context):
    forecast = re.search(rf'\b(?:FORECAST|EST\.?)\s+({_NUMBER})', context, re.I)
    previous = re.search(rf'\b(?:PREVIOUS|PREV)\s+({_NUMBER})', context, re.I)
    revised = re.search(rf'\bPREV R\s+({_NUMBER})', context, re.I)
    return tuple(_value(a) for a in (actual, forecast[1] if forecast else '',
                                     previous[1] if previous else '', revised[1] if revised else ''))


def parse(title, excerpt):
    title = ' '.join(str(title or '').split()).replace('\ufe0f', '')
    excerpt = str(excerpt or '')[:2000]
    for metric, name in _NAMES:
        match = re.fullmatch(
            rf'{_PREFIX}(?:(?P<pre>{_MONTH})\.?\s+)?{name}'
            rf'(?:\s+(?P<post>{_MONTH})\.?)?\s*:?\s*(?:ACTUAL\s+)?(?P<actual>{_NUMBER})'
            rf'(?P<context>\s*\((?:FORECAST|EST)\b[^)]{{1,100}}\)|;\s*EST\.\s+{_NUMBER})'
            r'(?:\s+\$MACRO(?:\|FJ)?)?', title, re.I,
        )
        if match:
            month = (match['pre'] or match['post'] or '')[:3].lower()
            family = _GROUP.get(metric, 'ism')
            figures = {metric: _values(match['actual'], match['context'])}
            for submetric, name in _SOURCE_FIELDS:
                if family not in {'ism', 'jolts'} or (family == 'ism') != submetric.startswith('ism_'):
                    continue
                line = re.search(rf'^\s*-\s*{name}:\s*({_NUMBER})\s*\(([^)]{{1,100}})\)\s*$',
                                 excerpt, re.I | re.M)
                if line:
                    figures[submetric] = _values(line[1], line[2])
            return Bulletin(family, month, figures)
    construction = re.match(
        rf'{_PREFIX}Construction Spending (?:surges?|jumps?|rises?)\s+'
        rf'({_NUMBER})\s+in\s+({_MONTH})\b', title, re.I,
    )
    if construction:
        def captured(pattern, index=1):
            match = re.search(pattern, excerpt, re.I)
            return _value(match[index]) if match else ''
        figures = {'construction': (_value(construction[1]),
            captured(rf'\b(?:expectations|forecast) of\s+({_NUMBER})'),
            captured(rf'\brevised to\s+{_NUMBER}\s+from\s+({_NUMBER})'),
            captured(rf'\brevised to\s+({_NUMBER})\s+from\s+{_NUMBER}'))}
        for metric in ('private', 'public'):
            change = re.search(rf'\b{metric} construction(?: spending)?\s+(rose|increased|fell|dropped)\s+({_NUMBER})',
                               excerpt, re.I)
            if change:
                value = _value(change[2])
                if change[1].lower() in {'fell', 'dropped'}:
                    value = '-' + value.lstrip('-')
                figures[metric] = (value, '', '', '')
        annualized = captured(rf'\bannualized\s+\$({_NUMBER})\s+trillion\b')
        if annualized:
            figures['annualized'] = (annualized, '', '', '')
        return Bulletin('construction', construction[2][:3].lower(), figures)
    return None


def _equivalent(a, b):
    unit_a, unit_b = (v[-1] if v[-1] in 'M%' else '' for v in (a, b))
    if unit_a != unit_b:
        return False
    aa, bb = (Decimal(v.rstrip('M%')) for v in (a, b))
    if aa == bb:
        return True
    # Accept a rounded copy, not an arbitrary tolerance across measured values.
    exponent = max(aa.as_tuple().exponent, bb.as_tuple().exponent)
    quantum = Decimal(1).scaleb(exponent)
    return aa.quantize(quantum, rounding=ROUND_HALF_UP) == bb.quantize(quantum, rounding=ROUND_HALF_UP)


def combine(old, new):
    """Return combined facts and the additions, or None on conflicting actuals."""
    result, additions = dict(old), {}
    for key, facts in new.items():
        previous = old.get(key, ('', '', '', ''))
        if any(v and w and not _equivalent(v,w) for v,w in zip(previous,facts)):
            return None
        combined = tuple(max((before, after), key=len) for before, after in zip(previous, facts))
        result[key] = combined
        if any(after and not before for before, after in zip(previous, facts)):
            additions[key] = combined
    return result, additions


def _same_period(a, b):
    return not a or not b or a == b


def render(family, period, figures, *, addition=False):
    title = '📰 ' + LABELS[family] + (' · ' + MONTHS[period] if period else '')
    if addition:
        title += ' · נתונים נוספים'
    return '\n'.join([title, *(LABELS[k] + ': ' + ' · '.join(
        f'{field} {v}' for field,v in zip(_FIELDS,figures[k]) if v)
        for k in LABELS if k in figures)])


def _rendered_facts(message):
    reverse = {v:k for k,v in LABELS.items()}
    facts = {}
    for line in message.splitlines()[1:]:
        label, marker, values = line.partition(': ')
        if not marker or label not in reverse:
            continue
        fields = {part.rpartition(' ')[0]:part.rpartition(' ')[2] for part in values.split(' · ')}
        values = tuple(fields.get(field, '') for field in _FIELDS)
        if values[0] and all(not v or re.fullmatch(_NUMBER,v) for v in values):
            facts[reverse[label]] = values
    return facts


def prepare(cur, row, bulletin, now):
    """Return a new payload, or suppress/merge with an exact live outbox row."""
    from news_pipeline import _loads, _parse_time, _z

    published = _parse_time(row['published_at'])
    prior = cur.execute("""
        SELECT seen.id,seen.title,seen.source_facts_json,o.id outbox_id,o.message,o.status,o.attempts
        FROM scanner_news_broadcast_alerts a
        JOIN scanner_news seen ON seen.id=a.news_id
        JOIN scanner_telegram_outbox o
          ON o.dedupe_key=('market-news:' || CAST(seen.id AS TEXT) || ':' || a.event_version)
        WHERE a.channel='market' AND seen.provider='telegram_channels'
          AND seen.published_at BETWEEN ? AND ?
          AND o.status IN ('pending','retry','sending','sent')
        ORDER BY o.id DESC LIMIT 80
    """,(_z(published-WINDOW),_z(published+WINDOW))).fetchall()
    seen = {}
    pending = None
    used_in_prior_send = False
    period = bulletin.period
    label = '📰 ' + LABELS[bulletin.family]
    for entry in prior:
        if not entry['message'].startswith(label):
            continue
        body_title=entry['message'].split('\n',1)[0]
        recorded_period=next((month for month,he in MONTHS.items() if f' · {he}' in body_title),'')
        info = _loads(entry['source_facts_json'], {})
        original = parse(entry['title'], info.get('source_excerpt','')) if isinstance(info,dict) else None
        if not original or original.family != bulletin.family:
            continue
        recorded_period=recorded_period or original.period
        if not _same_period(period,recorded_period):
            continue
        recorded = _rendered_facts(entry['message'])
        fits = combine(recorded, bulletin.figures)
        combined = combine(seen, recorded)
        if not fits or not combined:
            continue
        period = period or recorded_period
        seen = combined[0]
        if entry['status']=='pending' and entry['attempts']==0 and pending is None:
            pending=entry
        else:
            used_in_prior_send = True
    combined, extra = combine(seen, bulletin.figures)
    if pending is not None and not used_in_prior_send:
        cur.execute("""UPDATE scanner_telegram_outbox SET message=?
                       WHERE id=? AND status='pending' AND attempts=0 AND message=?""",
                    (render(bulletin.family,period,combined),pending["outbox_id"],pending["message"]))
        if cur.rowcount:
            return None
    return render(bulletin.family,period,extra,addition=bool(seen)) if extra else None
