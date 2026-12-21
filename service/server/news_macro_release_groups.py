"""Present several relays of one measured release as one bulletin.

Identity uses a recognized release family and the reported period, when
provided. Formats without a period can meet only within one short bulletin
window. Parse only explicit values and retain conflicting figures separately.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
import re

import news_eurozone_cpi as euro_cpi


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
    'michigan': 'סקר הצרכנים של אוניברסיטת מישיגן', 'sentiment': 'מדד אמון הצרכנים',
    'conditions': 'מדד התנאים הכלכליים הנוכחיים', 'expectations': 'מדד ציפיות הצרכנים',
    'inflation_1y': 'ציפיות אינפלציה לשנה', 'inflation_long': 'ציפיות אינפלציה ל־5–10 שנים',
    'australia_unemployment': 'שוק העבודה באוסטרליה', 'au_rate': 'שיעור האבטלה',
    'dutch_unemployment': 'שוק העבודה בהולנד', 'nl_rate': 'אבטלה',
    'swiss_unemployment': 'אבטלה בשווייץ',
    'swiss_sa': 'מתואם עונתית',
    'swiss_nsa': 'ללא תיאום עונתי',
    euro_cpi.FAMILY: 'מדד המחירים לצרכן בגוש האירו',
    'ez_yoy': 'המדד הכללי (שנתי)',
    'ez_mom': 'המדד הכללי (חודשי)',
    'ez_core_yoy': 'מדד הליבה (שנתי)',
    'norway_cpi': 'מדד המחירים לצרכן בנורווגיה',
    'norway_cpi_yoy': 'מדד כללי (שנתי)',
    'norway_cpi_mom': 'מדד כללי (חודשי)',
    'norway_core_yoy': 'מדד ליבה (שנתי)',
    'norway_core_mom': 'מדד ליבה (חודשי)',
    'sweden_budget': 'מאזן התקציב בשוודיה',
    'sweden_balance_sek': 'מאזן (SEK)',
    'ivey': 'מדד מנהלי הרכש של Ivey בכלל המשק הקנדי', 'ivey_index': 'המדד',
}
_PREFIX = r'(?:[❗‼*]\s*)?(?:BREAKING:\s*)?U\.?S\.?\s+'
_MONTH = r'Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?'
_NUMBER = r'[+\-\u2212]?\d{1,5}(?:\.\d{1,6})?\s*[%MBT]?'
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
_FAMILIES = frozenset({'michigan', 'ivey'})
_MARKET = r'(?:[❗‼*]\s*)?(?:BREAKING:\s*)?(?:U\.?S\.?\s+)?'
_MICHIGAN = r'(?:Univ(?:ersity)?\.?\s+(?:of\s+)?Michigan|U(?:\.|)\s*Michigan)'
_TAIL = r'(?:\s+\$MACRO)?(?:\s*\|FJ)?[.]?'
_EDITION = {'prelim': 'ראשוני', 'p': 'ראשוני', 'preliminary': 'ראשוני',
            'final': 'סופי', 'revised': 'מתוקן'}
_MICHIGAN_METRICS = {
    'sentiment': r'(?:Consumer\s+)?Sentiment',
    'conditions': r'(?:Current\s+)?Conditions?',
    'expectations': r'(?:Consumer\s+)?Expectations',
    'inflation_1y': r'1[ -]?(?:Y(?:R)?|YEAR)\s+Inflation(?: Expectations)?',
    'inflation_long': r'5(?:[–-]10)?[ -]?(?:Y(?:R)?|YEAR)\s+Inflation(?: Expectations)?',
}
_FORBIDDEN = re.compile(r'\?|\b(?:preview|could|might|expected to|forecasts? for|scheduled for)\b', re.I)


@dataclass(frozen=True)
class Bulletin:
    family: str
    period: str
    figures: dict
    edition: str = ''
    year: str = ''


def _value(text):
    return re.sub(r'\s+', '', text or '').upper().replace('−', '-').lstrip('+')


def _values(actual, context):
    forecast = re.search(rf'\b(?:FORECAST|EST\.?)(?:\s*:\s*|\s+|(?=[+\-\u2212]))({_NUMBER})', context, re.I)
    previous = re.search(rf'\b(?:PREVIOUS|PRIOR|PREV)(?:\s*:\s*|\s+|(?=[+\-\u2212]))({_NUMBER})', context, re.I)
    revised = re.search(rf'\bPREV R\s+({_NUMBER})', context, re.I)
    return tuple(_value(a) for a in (actual, forecast[1] if forecast else '',
                                     previous[1] if previous else '', revised[1] if revised else ''))


def _observation(title, excerpt):
    if _FORBIDDEN.search(title):
        return None
    for metric, metric_label in _MICHIGAN_METRICS.items():
        match = re.fullmatch(
            rf'{_MARKET}{_MICHIGAN}\s+{metric_label}'
            rf'(?:\s+(?P<month>{_MONTH})\.?(?:\s+(?P<year>20\d{{2}}))?)?'
            rf'(?:\s+(?P<edition>{"|".join(_EDITION)}))?\s*:?\s*(?:(?P<actual_word>ACTUAL)\s+)?'
            rf'(?P<value>{_NUMBER})\s*\((?P<context>[^)]{{1,120}})\){_TAIL}', title, re.I,
        )
        if not match:
            continue
        fields = _values(match['value'], match['context'])
        if not fields[2] or any(v and v.endswith('%') != metric.startswith('inflation_') for v in fields):
            return None
        if not (match['actual_word'] or match['month'] or match['edition']):
            return None
        figures = {metric: fields}
        for key, label in _MICHIGAN_METRICS.items():
            if key == metric:
                continue
            sub = re.search(rf'(?:^|\n|\s[-–]\s)\s*{label}:\s*({_NUMBER})\s*\(([^)]{{1,120}})\)',
                            excerpt, re.I)
            if sub:
                details = _values(sub[1], sub[2])
                if details[2] and all(not v or v.endswith('%') == key.startswith('inflation_') for v in details):
                    figures[key] = details
        return Bulletin('michigan', (match['month'] or '')[:3].lower(), figures,
                        _EDITION.get((match['edition'] or '').lower(), ''), match['year'] or '')
    match = re.fullmatch(
        rf'(?:[❗‼*]\s*)?(?:BREAKING:\s*)?(?:Canadian|Canada)\s+(?:Ivey PMI)(?:\s+SA)?'
        rf'(?:\s+(?P<month>{_MONTH})\.?(?:\s+(?P<year>20\d{{2}}))?)?'
        rf'\s*:?\s*(?:ACTUAL\s+)?(?P<value>{_NUMBER})\s*\((?P<context>[^)]{{1,120}})\){_TAIL}', title, re.I,
    )
    if match:
        fields = _values(match['value'], match['context'])
        if fields[2] and all(not v or not v.endswith(('M','%')) for v in fields):
            return Bulletin('ivey', (match['month'] or '')[:3].lower(), {'ivey_index': fields}, '', match['year'] or '')
    summary = re.fullmatch(
        rf'{_MARKET}Consumer Sentiment (?:beats?|misses?) (?:market )?expectations in ({_MONTH}){_TAIL}',
        title, re.I,
    )
    if summary:
        main = re.search(
            rf'\b{_MICHIGAN}\s+consumer sentiment\s+(?:rose|fell|climbed|dropped) to '
            rf'({_NUMBER}) in ({_MONTH})\b', excerpt, re.I,
        )
        if main and main[2][:3].lower() == summary[1][:3].lower() and not _value(main[1]).endswith(('M','%')):
            # A relay's paraphrase identifies the actual and the period. Its
            # unlabeled comparisons cannot establish a consensus or a prior.
            return Bulletin('michigan', main[2][:3].lower(), {'sentiment': (_value(main[1]), '', '', '')})
    return None


# A relay can publish both a dated, seasonally adjusted poll comparison
# and an undated ACTUAL tuple. Its direction verb can contradict the numbers;
# display the measurements, never infer direction from the poll or the verb.
_JOBLESS_RATE = r'(?:[0-9]{1,2}(?:\.[0-9]{1,4})?|100(?:\.0{1,4})?)%'
_AU_PREFIX = r'(?:[❗‼*]\s*)?(?:BREAKING:\s*)?Australia(?:n)? '
_AU_POLL = re.compile(
    _AU_PREFIX + rf'(?P<month>{_MONTH}|Sept)\.?(?: (?P<year>20\d{{2}}))? unemployment rate '
    rf'(?:(?:rises?|falls?|rose|fell|drops?)(?: to)? |at )?(?P<actual>{_JOBLESS_RATE}),? '
    rf'(?:seasonally adjusted|s/adj) \(poll(?: forecast)?:? (?P<forecast>{_JOBLESS_RATE})\)' + _TAIL, re.I)
_AU_ACTUAL = re.compile(
    _AU_PREFIX + rf'unemployment rate actual (?P<actual>{_JOBLESS_RATE}) '
    rf'\(forecast (?P<forecast>{_JOBLESS_RATE}), previous (?P<previous>{_JOBLESS_RATE})\)' + _TAIL, re.I)
_AU_FAMILY = 'australia_unemployment'
_ADJUSTED = 'בניכוי עונתיות'


def _australia_unemployment(title, excerpt):
    match = _AU_POLL.fullmatch(title) or _AU_ACTUAL.fullmatch(title)
    if not match:
        return None
    from news_copy import has_source_detail

    if has_source_detail(title, excerpt.replace('\ufe0f', '')):
        return None  # Additional series, revisions and commentary must remain intact.
    fields = match.groupdict()
    month = fields.get('month', '')[:3].lower()
    values = (fields['actual'], fields['forecast'], fields.get('previous', ''), '')
    return Bulletin(_AU_FAMILY, month, {'au_rate': values},
                    edition=_ADJUSTED if month else '', year=fields.get('year') or '')


# The Dutch ACTUAL wire has no month or consensus; the short CBS relay
# provides a month, not a second observation. Never treat a dash as zero.
_NL_FAMILY = 'dutch_unemployment'
_JOBLESS_FAMILIES = frozenset({_AU_FAMILY, _NL_FAMILY})
_NL_PREFIX = re.compile(r'^(?:[❗‼*]\s*)?(?:BREAKING:\s*)?(?:🇳🇱\s*)?', re.I)
_NL_ACTUAL = re.compile(
    rf'Dutch unemployment rate (?:SA|\(SA\)) actual (?P<actual>{_JOBLESS_RATE}) '
    rf'\(forecast (?:(?P<forecast>{_JOBLESS_RATE})|[-–—]), previous (?P<previous>{_JOBLESS_RATE})\)'
    + _TAIL, re.I)
_NL_CBS = re.compile(
    rf'Dutch (?P<month>{_MONTH}|Sept)\.? unemployment rate at (?P<actual>{_JOBLESS_RATE}): CBS'
    + _TAIL, re.I)


def _dutch_unemployment(title, excerpt):
    title = _NL_PREFIX.sub('', title)
    match = _NL_ACTUAL.fullmatch(title) or _NL_CBS.fullmatch(title)
    if not match:
        return None
    from news_copy import has_source_detail

    if has_source_detail(title, _NL_PREFIX.sub('', excerpt.strip().replace('\ufe0f', ''))):
        return None
    fields = match.groupdict()
    month = fields.get('month', '')[:3].lower()
    values = (fields['actual'], fields.get('forecast') or '', fields.get('previous', ''), '')
    return Bulletin(_NL_FAMILY, month, {'nl_rate': values}, edition='' if month else _ADJUSTED)


_REGIONAL_SERIES = (
    ('swiss_unemployment', 'swiss_nsa',
     r'(?:Swiss|Switzerland)\s+Unemployment Rate\s+(?:unadjusted|NSA|not seasonally adjusted)', '%'),
    ('swiss_unemployment', 'swiss_sa',
     r'(?:Swiss|Switzerland)\s+Unemployment Rate\s+(?:adjusted|SA|seasonally adjusted)', '%'),
    ('sweden_budget', 'sweden_balance_sek', r'Sweden\s+Budget Balance\s*\(SEK\)', 'B'),
)


def _regional_release(title):
    # The lead series and its labeled values are authoritative for this copy.
    # A relay's excerpt may repeat the release with a different adjustment basis.
    for family, key, series, unit in _REGIONAL_SERIES:
        match = re.fullmatch(
            rf'(?:BREAKING:\s*)?{series}(?:\s+(?P<month>{_MONTH})\.?(?:\s+(?P<year>20\d{{2}}))?)?'
            rf'\s*:?\s*(?:ACTUAL\s+)?(?P<actual>{_NUMBER})\s*\((?P<context>[^)]{{1,120}})\){_TAIL}',
            title, re.I)
        if match:
            figures = _values(match['actual'], match['context'])
            if not figures[2] or any(v and not v.endswith(unit) for v in figures):
                return None
            return Bulletin(family, (match['month'] or '')[:3].lower(), {key: figures},
                            year=match['year'] or '')
    return None


_NORWAY_CPI = r'(?:Norway|Norwegian)\s+'
_CPI_METRIC = (
    r'CPI(?P<core>\s+(?:Underlying|Core))?\s+'
    r'\(?(?:(?P<yearly>Y\s*/?\s*O?Y)|M\s*/?\s*O?M)\)?'
)
_CPI_PERIOD = rf'(?:\s+(?P<month>{_MONTH})\.?(?:\s+(?P<year>20\d{{2}}))?)?'
_CPI_VALUES = rf'\s*:?\s*(?:ACTUAL\s+)?(?P<value>{_NUMBER})\s*\((?P<context>[^)]{{1,120}})\)'


def _norway_cpi(title, excerpt):
    lead = re.fullmatch(rf'{_NORWAY_CPI}{_CPI_METRIC}{_CPI_PERIOD}{_CPI_VALUES}{_TAIL}', title, re.I)
    if not lead:
        return None
    fields = {}
    extra = re.finditer(rf'^\s*-\s*{_CPI_METRIC}{_CPI_VALUES}\s*(?:\(\))?\s*$', excerpt, re.I | re.M)
    for match in (lead, *extra):
        figures = _values(match['value'], match['context'])
        if not figures[2] or any(v and not v.endswith('%') for v in figures):
            continue
        basis = 'core' if match['core'] else 'cpi'
        period = 'yoy' if match['yearly'] else 'mom'
        fields.setdefault(f'norway_{basis}_{period}', figures)
    if fields:
        return Bulletin('norway_cpi', (lead['month'] or '')[:3].lower(), fields, year=lead['year'] or '')
    return None


def parse(title, excerpt):
    title = ' '.join(str(title or '').split()).replace('\ufe0f', '')
    excerpt = str(excerpt or '')[:2000]
    if bulletin := (euro_cpi.parse(title, excerpt) or _australia_unemployment(title, excerpt)
                    or _dutch_unemployment(title, excerpt)
                    or _regional_release(title) or _norway_cpi(title, excerpt) or _observation(title, excerpt)):
        return bulletin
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


def public_release(row, facts):
    """Keep existing specialist, licensed and hourly-only provider contracts."""
    from news_hourly_digest import YAHOO_PROVIDERS

    provider = row.get('provider')
    if not provider or provider in YAHOO_PROVIDERS | {'global_voices'} or row.get('scope') != 'market':
        return None
    release = parse(facts['title'], facts['source_excerpt'])
    if release and release.family == euro_cpi.FAMILY and (
            row.get('source_kind') != 'telegram_post' or not row.get('publisher')):
        return None
    if release and release.family in _JOBLESS_FAMILIES | {euro_cpi.FAMILY}:
        # Structured bulletins enqueue directly; don't promote a held/digest item.
        from news_publication_gate import decide

        if provider != 'telegram_channels' or decide(row, 'market_news').disposition != 'direct':
            return None
    if release and (provider == 'telegram_channels' or release.family in _FAMILIES):
        return release
    return None


def _equivalent(a, b, *, exact=False):
    unit_a, unit_b = (v[-1] if v[-1] in 'MBT%' else '' for v in (a, b))
    if unit_a != unit_b:
        return False
    aa, bb = (Decimal(v.rstrip('MBT%')) for v in (a, b))
    if aa == bb:
        return True
    if exact:
        return False
    # Accept a rounded copy, not an arbitrary tolerance across measured values.
    exponent = max(aa.as_tuple().exponent, bb.as_tuple().exponent)
    quantum = Decimal(1).scaleb(exponent)
    return aa.quantize(quantum, rounding=ROUND_HALF_UP) == bb.quantize(quantum, rounding=ROUND_HALF_UP)


def combine(old, new, *, variable_expectations=False):
    """Return combined facts and the additions, or None on conflicting actuals."""
    result, additions = dict(old), {}
    for key, facts in new.items():
        previous = old.get(key, ('', '', '', ''))
        conflicts = {index for index, (v, w) in enumerate(zip(previous, facts))
                     if v and w and v != w and
                     (v == '?' or w == '?' or not _equivalent(v, w, exact=key in {'au_rate', 'nl_rate'}))}
        if conflicts - ({1} if variable_expectations else set()):
            return None
        combined = tuple(max((before, after), key=len) for before, after in zip(previous, facts))
        if 1 in conflicts:
            combined = (combined[0], '?', *combined[2:])
        result[key] = combined
        if any(after and not before for before, after in zip(previous, facts)):
            additions[key] = combined
    return result, additions


def _same_period(a, b):
    return not a or not b or a == b


def render(family, period, figures, *, addition=False, edition='', year=''):
    title = '📰 ' + LABELS[family] + (' · ' + MONTHS[period] + (f' {year}' if year else '') if period else '')
    if family == _NL_FAMILY and period:
        title += ' · לפי CBS'
    if edition:
        title += ' · ' + edition
    if addition:
        title += ' · נתונים נוספים'
    return '\n'.join([title, *(LABELS[k] + ': ' + ' · '.join(
        f'{field} {v if v != "?" else "לא אחיד"}' for field,v in zip(_FIELDS,figures[k]) if v)
        for k in LABELS if k in figures)])


def _rendered_facts(message):
    reverse = {v:k for k,v in LABELS.items()}
    facts = {}
    for line in message.splitlines()[1:]:
        label, marker, values = line.partition(': ')
        if not marker or label not in reverse:
            continue
        fields = dict(part.replace('לא אחיד', '?').rsplit(' ', 1) for part in values.split(' · ')
                      if ' ' in part)
        values = tuple(fields.get(field, '') for field in _FIELDS)
        if values[0] and all(not v or (v == '?' and i == 1) or re.fullmatch(_NUMBER,v) for i,v in enumerate(values)):
            facts[reverse[label]] = values
    return facts


def regional_copy_matches(title, message):
    """Validate each source field against its own series, slot, sign and unit."""
    bulletin = _regional_release(' '.join(str(title or '').split()))
    if not bulletin:
        return True
    rendered = _rendered_facts(message)
    for metric, expected in bulletin.figures.items():
        actual = rendered.get(metric, ('', '', '', ''))
        for index, (original, shown) in enumerate(zip(expected, actual)):
            if original and not (shown and (
                    (index == 1 and shown == '?') or _equivalent(original, shown))):
                return False
    return True


def digest_increment(conn, source, now):
    """Project the new figures against rendered, acknowledged direct releases."""
    from news_pipeline import _published_time, _z
    from news_quality import source_facts

    facts = source_facts(source)
    bulletin = parse(facts['title'], facts['source_excerpt'])
    if not bulletin or not bulletin.period or not bulletin.edition or not bulletin.year:
        return None
    observed = _published_time(source['published_at'])
    if not observed:
        return None
    rows = conn.execute("""SELECT seen.title,seen.source_facts_json,o.message
        FROM scanner_news_broadcast_alerts a JOIN scanner_news seen ON seen.id=a.news_id
        JOIN scanner_telegram_outbox o
          ON o.dedupe_key='market-news:' || CAST(seen.id AS TEXT) || ':' || a.event_version
        WHERE a.channel='market' AND a.event_version=seen.content_hash AND o.status='sent' AND o.sent_at<=?
          AND seen.published_at BETWEEN ? AND ?
        ORDER BY o.id DESC LIMIT 32""", (_z(now), _z(observed-WINDOW), _z(observed+WINDOW)))
    shown = {}
    for item in rows:
        if not item['message'].startswith('📰 ' + LABELS[bulletin.family]):
            continue
        previous = source_facts(dict(item))
        original = parse(previous['title'], previous['source_excerpt'])
        heading = item['message'].splitlines()[0]
        if (not original or original.family != bulletin.family
                or f' · {MONTHS[bulletin.period]} {bulletin.year}' not in heading
                or ' · '+bulletin.edition not in heading):
            continue
        combined = combine(shown, _rendered_facts(item['message']), variable_expectations=True)
        if not combined:
            return None
        shown = combined[0]
    if not shown or not (result := combine(shown, bulletin.figures, variable_expectations=True)):
        return None
    extra = result[1]
    if not extra:
        return ''
    return render(bulletin.family, bulletin.period, extra, addition=True,
                  edition=bulletin.edition, year=bulletin.year).removeprefix('📰 ')


def prepare(cur, row, bulletin, now):
    """Return a new payload, or suppress/merge with an exact live outbox row."""
    from news_pipeline import _loads, _parse_time, _z

    if bulletin.family == euro_cpi.FAMILY:
        # The source has no period. Only group after each direct enqueue succeeds.
        return render(bulletin.family, '', bulletin.figures, edition=bulletin.edition)
    published = _parse_time(row['published_at'])
    window = timedelta(minutes=15) if bulletin.family == 'norway_cpi' else WINDOW
    if bulletin.family == _AU_FAMILY:
        window = COLLECT_FOR  # One relay has no explicit period; don't match beyond the collection window.
    prior = cur.execute("""
        SELECT seen.id,seen.title,seen.source_facts_json,seen.content_hash,a.event_version,
               o.id outbox_id,o.message,o.status,o.attempts
        FROM scanner_news_broadcast_alerts a
        JOIN scanner_news seen ON seen.id=a.news_id
        JOIN scanner_telegram_outbox o
          ON o.dedupe_key=('market-news:' || CAST(seen.id AS TEXT) || ':' || a.event_version)
        WHERE a.channel='market'
          AND seen.published_at BETWEEN ? AND ?
          AND o.status IN ('pending','retry','sending','sent')
        ORDER BY o.id DESC LIMIT 80
    """,(_z(published-window),_z(published+window))).fetchall()
    seen = {}
    pending = None
    used_in_prior_send = False
    period = bulletin.period
    edition, year = bulletin.edition, bulletin.year
    variable_expectations = bulletin.family in _FAMILIES | {'norway_cpi'} or any(
        family == bulletin.family for family, *_ in _REGIONAL_SERIES)
    label = '📰 ' + LABELS[bulletin.family]
    for entry in prior:
        if not entry['message'].startswith(label):
            continue
        if bulletin.family in _JOBLESS_FAMILIES and entry['content_hash'] != entry['event_version']:
            continue
        body_title=entry['message'].split('\n',1)[0]
        recorded_period=next((month for month,he in MONTHS.items() if f' · {he}' in body_title),'')
        info = _loads(entry['source_facts_json'], {})
        original = parse(entry['title'], info.get('source_excerpt','')) if isinstance(info,dict) else None
        if not original or original.family != bulletin.family:
            continue
        recorded_period=recorded_period or original.period
        recorded_edition = next((value for value in set(_EDITION.values()) | {_ADJUSTED}
                                 if ' · ' + value in body_title), original.edition)
        matched_year = re.search(r'\b20\d{2}\b', body_title)
        recorded_year = matched_year[0] if matched_year else original.year
        if not (_same_period(period,recorded_period) and _same_period(edition,recorded_edition)
                and _same_period(year,recorded_year)):
            continue
        recorded = _rendered_facts(entry['message'])
        fits = combine(recorded, bulletin.figures, variable_expectations=variable_expectations)
        if bulletin.family in _JOBLESS_FAMILIES and not fits:
            break  # A changed figure (even a return to an older value) is a new print.
        if not fits and variable_expectations:
            # Conflicting actuals in copies of the same release are unresolved.
            # An explicitly labeled revised/final release has its own edition.
            return None
        combined = combine(seen, recorded, variable_expectations=variable_expectations)
        if not fits or not combined:
            continue
        period = period or recorded_period
        edition, year = edition or recorded_edition, year or recorded_year
        seen = combined[0]
        if entry['status']=='pending' and entry['attempts']==0 and pending is None:
            pending=entry
        else:
            used_in_prior_send = True
    combined, extra = combine(seen, bulletin.figures, variable_expectations=variable_expectations)
    if pending is not None and not used_in_prior_send:
        cur.execute("""UPDATE scanner_telegram_outbox SET message=?
                       WHERE id=? AND status='pending' AND attempts=0 AND message=?""",
                    (render(bulletin.family,period,combined,edition=edition,year=year),pending["outbox_id"],pending["message"]))
        if cur.rowcount:
            return None
    return render(bulletin.family,period,extra,addition=bool(seen),edition=edition,year=year) if extra else None
