"""Source-independent publication checks for factual releases."""
import os
import re
from decimal import Decimal

from news_copy import complementary_text
from news_official_macro import MONTHS


FLAG = 'TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED'
MISSING = 'public_news_source_fact_missing'
OMITTED = 'public_news_fact_missing_from_message'
UNGROUNDED = 'public_news_fact_not_grounded'
_KEYS = {'market_news': 'market-news', 'stock_news': 'stock-news',
         'watchlist_news': 'watchlist-news', 'position_news': 'news'}
_PERIOD = re.compile(r'\b(' + '|'.join(MONTHS) + r')\s+(20\d{2})\b', re.I)
_QUARTER = re.compile(r'\b(?:q([1-4])|(first|second|third|fourth) quarter)\b', re.I)
_QUARTERS_HE = ('ראשון', 'שני', 'שלישי', 'רביעי')
_STAT_TITLE = re.compile(
    r'^(?:(?:euro area|u\.s\.|us|uk|[a-z]+) )?(?:bank interest rate statistics|'
    r'consumer price index|producer price index|employment situation|job openings and labor turnover|'
    r'(?:advance |second |third )?gross domestic product(?: estimate)?|personal income and outlays)'
    r'\s*(?:[–—:-]\s*[a-z]+(?:\s+20\d{2})?|\([a-z]+\s+20\d{2}\))?\s*$', re.I)
_RESULTS_TITLE = re.compile(
    r"^.{2,140}?\b(?:reports?|announces?|releases?|publishes?)\s+(?:its\s+)?"
    r"(?:[\w -]+?\s)?(?:quarter(?:ly)?|annual|year.end|first.half|full.year|q[1-4])\b"
    r".{0,48}\b(?:financial |earnings )?results\s*[.!]?\s*$", re.I)
_REPORT_TITLE = re.compile(
    r"^.{2,140}?\b(?:reports?|announces?|releases?|publishes?|issues?)\s+"
    r"(?:(?:a|an|the|its)\s+)?[^:;!?]{0,90}\breport(?: on [^:;.!?]{3,70})?\s*[.!]?\s*$", re.I)
_HE_REPORT_TITLE = re.compile(r'^.{2,100}\s(?:פרסמ[הו]|פרסם|מפרסמ[תה]|מפרסם)\s+(?:את\s+)?'
                             r'דו[״"]?ח(?:\s+(?:התקדמות|תקופתי|שנתי|רבעוני|חדש|מעודכן))?\s*[.!]?\s*$')
_DECLARATION_ONLY = re.compile(
    r'\b(?:has released|released|publishes?|published|issues?|issued|announces?|'
    r'announced|provides?)\b.{0,100}\b(?:results|report|statistics|update)\s*[.!]?\s*$', re.I)
_FINDING = re.compile(
    r'\b(?:rose|fell|increased|decreased|expanded|contracted|reached|stood at|'
    r'grew|declined|changed|remained|started|starts?|begin(?:s|ning)?|'
    r'approved|rejected|completed|signed|agreed|opened|plans? to|launched|'
    r'identified|found|exceeded|missed|total(?:ed|led)|expects? to)\b', re.I)
_HE_ACTION = re.compile(
    r'(?:על[הת]|ירד|עלה ל|גדל|קטנ|התרחב|התכווץ|עמד|נותר|נשאר|'
    r'התחיל|יתחיל|להתחיל|להיפתח|יחל|אושר|אישר|דחה|השלימ|נחתם|חתמ|'
    r'סיכמ|השיק|נפתח|זיהה|מצא|עקף|הסתכמ|צפוי|מתוכנ)')
_REPORT_CONCLUSION = re.compile(
    r'\b(?:report|review|study|analysis|assessment|investigation)\s+'
    r'(?:concludes?|concluded|determines?|determined|finds?|found)\s+that\b', re.I)
_SENTENCE_END = re.compile(r'''(?<!\b[A-Z])[.!?]+[”’"']?(?=\s|$)''')
_SOURCE_ASSESSMENT = re.compile(
    r'(?P<unlikely>\b(?:unlikely|not likely|not expected)\b)'
    r'|(?P<likely>\b(?:likely|probable|expected)\b)'
    r'|(?P<insufficient_evidence>\b(?:not enough|insufficient) evidence\b)'
    r'|(?P<no_evidence>\bno evidence\b)'
    r'|(?P<evidence>\b(?:evidence of|evidence that)\b)', re.I)
_HE_ASSESSMENT = re.compile(
    r'(?P<unlikely>\b(?:(?:איננו|אינו|אינה|אינם|אינן|לא)\s+(?:סביר(?:ה|ים|ות)?|צפו[יה]+)|'
    r'אין זה סביר|ה?סבירות(?:\s+ל[^.!?\n]{1,90}?)?\s+נמוכה|ה?סיכוי(?:\s+ל[^.!?\n]{1,90}?)?\s+נמוך)\b)'
    r'|(?P<likely>\b(?:סביר(?:ה|ים|ות)?|ה?סבירות(?:\s+ל[^.!?\n]{1,90}?)?\s+גבוהה|'
    r'ה?סיכוי(?:\s+ל[^.!?\n]{1,90}?)?\s+גבוה|צפו[יה]+)\b)'
    r'|(?P<insufficient_evidence>\b(?:(?:אין|לא נמצאו?)\s+(?:די|מספיק)\s+(?:ראיות|עדויות)|'
    r'(?:הראיות|העדויות) אינן מספיקות)\b)'
    r'|(?P<no_evidence>\b(?:אין|לא נמצאו?|לא אותרו?)\s+(?:כל\s+)?(?:ראי(?:ה|ות)|עדו(?:ת|יות))\b)'
    r'|(?P<evidence>\b(?:נמצאו?|אותרו?|יש)\s+(?:ראי(?:ה|ות)|עדו(?:ת|יות))\b)')
_HE_ATTRIBUTION = re.compile(r'(?:לפי|על פי|מסקנת|כפי שעולה מ)\s*ה?(?:דו[״"]?ח|מחקר|סקירה)')
_AMOUNT = re.compile(
    r'(?<![\w.])(?P<value>[-−+]?\d[\d,]*(?:\.\d+)?)\s*'
    r'(?P<unit>%|per\s*cent\b|basis points?\b|bps?\b|'
    r'נקודות? בסיס|נ[״"׳\x27]?ב|אחוזים?|'
    r'billion\b|million\b|מיליארד(?:ים)?|מיליו(?:ן|נים))', re.I)
_UNIT = {'%': 'percent', 'percent': 'percent', 'per cent': 'percent',
         'billion': 'billion', 'million': 'million'}
_COUNT = re.compile(r'\b([1-9]\d{0,2}(?:,\d{3})+)\b')
_DATED = re.compile(r'\b20\d{2}\b')
_BPS_DIRECTION = re.compile(
    r'(?P<action>increased|decreased|rose|fell|על[תיה]|ירד[הו]?|עלייה|ירידה)'
    r'[^.;\n\d]{0,30}(?P<size>\d{1,3})\s*(?:basis points?|bps?\b|נקודות? בסיס|נ[״"׳\x27]?ב)', re.I)
_HE_NUMERIC_FINDING = re.compile(r'(?:ריבית|אינפלציה|מדד|משרו?ת|אבטלה|מובטלים|תעסוקה|'
                                r'צמיחה|תמ[״"]?ג|הכנסות|הוצאות|רווח|הפסד|שכר)')
_EN_NUMERIC_FINDING = re.compile(r'\b(?:rates?|interest|loans?|mortgages?|borrowing|inflation|index|prices?|jobs?|payrolls?|'
                                r'unemployment|openings|employment|gdp|income|outlays|sales|'
                                r'revenue|earnings|profit|loss|eps|wages?)\b', re.I)


def enabled():
    from operation_mode import news_only

    return os.getenv(FLAG, 'false').lower() == 'true' and news_only()


def release_type(title):
    """Identify notices that explicitly promise a report or a statistical print."""
    title = ' '.join(str(title or '').split())
    if _STAT_TITLE.fullmatch(title) or _RESULTS_TITLE.fullmatch(title):
        return 'numeric'
    if _REPORT_TITLE.fullmatch(title) or _HE_REPORT_TITLE.fullmatch(title):
        return 'report'
    return None


def _numbers(text):
    values = set()
    for match in _AMOUNT.finditer(text):
        unit = ' '.join(match['unit'].lower().split())
        if unit.startswith(('bp', 'basis', 'נקוד', 'נ')):
            unit = 'bps'
        elif unit.startswith('אחוז'):
            unit = 'percent'
        elif unit.startswith('מיליארד'):
            unit = 'billion'
        elif unit.startswith('מיליו'):
            unit = 'million'
        else:
            unit = _UNIT[unit]
        values.add((Decimal(match['value'].replace(',', '').replace('−', '-')), unit))
    values.update((Decimal(m.replace(',', '')), 'count') for m in _COUNT.findall(text))
    return values


def _excerpt(row):
    from news_quality import source_facts

    return source_facts(row)['source_excerpt'].strip()


def _basis_changes(text):
    up = {'increased', 'rose', 'עלת', 'עלי', 'עלה', 'עלייה'}
    return {(int(m['size']), m['action'].lower() in up) for m in _BPS_DIRECTION.finditer(text)}


def _qualitative_conclusion(excerpt):
    """Recognize an assessment within the report's explicitly attributed finding."""
    outcomes = set()
    for attribution in _REPORT_CONCLUSION.finditer(excerpt):
        clause = _SENTENCE_END.split(excerpt[attribution.end():], maxsplit=1)[0]
        if len(re.findall(r'\b[a-z]+\b', clause, re.I)) >= 5:
            outcomes.update(m.lastgroup for m in _SOURCE_ASSESSMENT.finditer(clause))
    return next(iter(outcomes)) if len(outcomes) == 1 else None


def _existing_report_finding(excerpt):
    return _FINDING.search(excerpt) or _HE_ACTION.search(excerpt) or _numbers(excerpt)


_OFFICIAL_HOSTS = {
    'bea': {'bea.gov', 'www.bea.gov', 'apps.bea.gov'},
    'bls': {'bls.gov', 'www.bls.gov'},
    'doj': {'justice.gov', 'www.justice.gov'},
    'ecb': {'ecb.europa.eu', 'www.ecb.europa.eu'},
    'eia': {'eia.gov', 'www.eia.gov'},
    'fda': {'fda.gov', 'www.fda.gov'},
    'federal_reserve': {'federalreserve.gov', 'www.federalreserve.gov'},
    'ftc': {'ftc.gov', 'www.ftc.gov'},
}


def _release_headline(text):
    from news_evidence import normalized

    return re.sub(r'\s*\|\s*FJ$', '', normalized(text), flags=re.I).casefold()


def retained_report_excerpt(row, source, raw):
    """Require a document link or a matching release from a verified publisher."""
    from urllib.parse import urlsplit

    from news_evidence import normalized
    from news_pipeline import _published_time
    from news_source_links import URL, safe_source_url

    published = _published_time(row.get('published_at'))
    if (not published or _published_time(source['published_at']) != published
            or source['provider'] == 'global_voices' or row.get('provider') == 'global_voices'
            or _release_headline(raw.get('title')) != _release_headline(row.get('title'))):
        return ''
    excerpt = URL.sub('', normalized(raw.get('source_excerpt'))).strip()
    if not excerpt or len(excerpt) > 2000 or not finding_evidence(row['title'], excerpt):
        return ''
    if source['url'] == row.get('url'):
        return excerpt

    # An ingest dedupe key alone is insufficient across URLs. The completing
    # source must be an existing official adapter with its own release URL or
    # an issuer's release from the validated wire adapter.
    link = safe_source_url(source['url'])
    if not link:
        return ''
    host = urlsplit(link).hostname
    official = host in _OFFICIAL_HOSTS.get(source['provider'], ())
    from news_events.yahoo_press_release import HOST, SOURCE_KIND, WIRES

    publisher = normalized(raw.get('publisher')).casefold()
    wire = (source['provider'] == 'yahoo_priority' and host == HOST
            and (raw.get('source_kind') or source['source_kind']) == SOURCE_KIND and publisher in WIRES)
    same_publisher = publisher and publisher == normalized(row.get('original_publisher') or row.get('publisher')).casefold()
    references = {safe_source_url(match.rstrip(').,;')) for match in URL.findall(_excerpt(row))}
    if not ((official and (same_publisher or link in references)) or (wire and same_publisher)):
        return ''
    return excerpt


def exact_document_excerpt(row, sources):
    """Select one unambiguous finding from retained release observations."""
    import json

    found = {}
    for source in sources:
        try:
            raw = json.loads(source['raw_metadata_json'] or '{}')
        except (TypeError, ValueError):
            continue
        if isinstance(raw, dict) and (excerpt := retained_report_excerpt(row, source, raw)):
            found[excerpt.casefold()] = excerpt
    return next(iter(found.values())) if len(found) == 1 else ''


def finding_evidence(title, excerpt):
    """Extract exact retained passages, with metadata derived from that same text."""
    kind = release_type(title)
    excerpt = str(excerpt or '')[:2000]
    if not kind or not _usable_excerpt(title, excerpt):
        return []
    periods = [m[0] for m in _PERIOD.finditer(title)]
    if quarter := _QUARTER.search(title):
        periods.append(quarter[0])
        if fiscal := re.search(r'\b(?:fiscal(?: year)?|fy)\s*20\d{2}\b', title, re.I):
            periods.append(fiscal[0])
    findings = []
    start = 0
    for end in [m.end() for m in _SENTENCE_END.finditer(excerpt)] + [len(excerpt)]:
        passage = excerpt[start:end].strip()
        start = end
        numbers = _numbers(passage)
        assessment = _qualitative_conclusion(passage)
        if kind == 'numeric':
            qualifies = bool(_EN_NUMERIC_FINDING.search(passage) and numbers)
        else:
            qualifies = bool(_existing_report_finding(passage) or assessment)
        if qualifies and not _DECLARATION_ONLY.fullmatch(passage):
            findings.append({
                'excerpt': passage,
                'periods': periods,
                'values': [[str(value), unit] for value, unit in sorted(numbers)],
                'assessment': assessment,
            })
        if len(findings) >= 8:
            break
    return findings


def _usable_excerpt(title, excerpt):
    return bool(excerpt and complementary_text(title, excerpt) and not _DECLARATION_ONLY.fullmatch(excerpt))


def hold_reason(row, reason):
    """Describe the observed failure stage without declaring a missed fact."""
    if reason == MISSING:
        return 'report_finding_unrecognized' if _usable_excerpt(row.get('title') or '', _excerpt(row)) else 'report_source_empty'
    return reason if reason in (OMITTED, UNGROUNDED) else None


def source_reason(row):
    title = row.get('title') or ''
    kind = release_type(title)
    if not kind:
        return None
    excerpt = _excerpt(row)
    if not _usable_excerpt(title, excerpt):
        return MISSING
    if kind == 'numeric':
        return None if _EN_NUMERIC_FINDING.search(excerpt) and _numbers(excerpt) else MISSING
    return None if _existing_report_finding(excerpt) or _qualitative_conclusion(excerpt) else MISSING


# Only the complete, standalone Swiss trade tuple has a known layout.
# A comma is a thousands separator, a dot a decimal, and the scale is
# local to each field. Never infer a unit or correction from the prior.
_TRADE_NUMBER = r'[+\-−]?(?:[0-9]{1,6}|[1-9][0-9]{0,2},[0-9]{3})(?:\.[0-9]{1,6})?'
_TRADE_AMOUNT = _TRADE_NUMBER + r' ?[MB]'
_SWISS_TRADE = re.compile(
    r'(?:[❗‼*]\s*)?(?:BREAKING:\s*)?(?:🇨🇭\s*)?(?:Swiss|Switzerland) trade balance '
    rf'actual (?P<actual>{_TRADE_AMOUNT}) \(forecast (?:(?P<forecast>{_TRADE_AMOUNT})|[-–—]), '
    rf'previous (?P<previous>{_TRADE_AMOUNT})\)(?: \$MACRO)?(?:\s*\|FJ)?\.?', re.I)
_SHOWN_TRADE = re.compile(
    rf'(?<![0-9.,+−-])({_TRADE_NUMBER})\s*(מיליון|מיליארד|million|billion|M|B)\b', re.I)


def swiss_trade_copy(row):
    """Render only the values in the retained wire, without rescaling them."""
    if row.get('provider') != 'telegram_channels' or row.get('scope', 'market') != 'market':
        return None
    title = ' '.join(str(row.get('title') or '').split()).replace('\ufe0f', '')
    match = _SWISS_TRADE.fullmatch(title)
    if not match:
        return None
    from news_copy import has_source_detail

    if has_source_detail(title, _excerpt(row).replace('\ufe0f', '')):
        return None
    parts = []
    for label, amount in zip(('בפועל', 'צפי', 'קודם'), match.groups()):
        if amount:
            value = amount[:-1].strip().replace('−', '-')
            unit = 'מיליון' if amount[-1].upper() == 'M' else 'מיליארד'
            parts.append(f'{label} {value} {unit}')
    return 'מאזן הסחר של שווייץ: ' + ' · '.join(parts)


_TRADE_FIGURE = rf'(?:[$€£¥]\s*)?{_TRADE_AMOUNT}'
_TRADE_FIELDS = re.compile(
    rf'\s*:?\s*actual\s*:?\s*(?P<actual>{_TRADE_FIGURE})\s*'
    rf'\((?:forecast\s+(?:(?P<forecast>{_TRADE_FIGURE})|[-–—]),\s*)?'
    rf'(?:previous|prior)\s+(?P<previous>{_TRADE_FIGURE})(?P<revision> revised)?\)'
    r'(?: \$MACRO)?(?:\s*\|FJ)?\.?', re.I)
_TRADE_COUNTRIES = {
    'us': 'ארה״ב', 'united states': 'ארה״ב', 'uk': 'בריטניה', 'united kingdom': 'בריטניה',
    'japan': 'יפן', 'canada': 'קנדה', 'canadian': 'קנדה', 'china': 'סין', 'chinese': 'סין',
    'australia': 'אוסטרליה', 'australian': 'אוסטרליה', 'germany': 'גרמניה', 'german': 'גרמניה',
    'new zealand': 'ניו זילנד', 'nz': 'ניו זילנד', 'italy': 'איטליה', 'italian': 'איטליה',
    'france': 'צרפת', 'french': 'צרפת', 'swiss': 'שווייץ', 'switzerland': 'שווייץ',
    'eurozone': 'גוש האירו', 'euro area': 'גוש האירו', 'india': 'הודו', 'israel': 'ישראל',
}


def national_trade_copy(row):
    """Render a standalone wire only. The relay tag $MACRO is not a currency."""
    if row.get('provider') != 'telegram_channels' or row.get('scope', 'market') != 'market':
        return None
    from news_copy import has_source_detail
    from news_macro_routing import _PREFIX, _NATIONAL_TRADE
    from news_macro_release_groups import MONTHS as months

    title = ' '.join(str(row.get('title') or '').split()).replace('\ufe0f', '')
    clean = _PREFIX.sub('', title)
    subject = _NATIONAL_TRADE.match(clean)
    if not subject or swiss_trade_copy(row):
        return None
    # -$1B and $-1B carry one sign. Require an unsigned digit after
    # the symbol when moving it, so a second sign never gets consumed.
    figures = re.sub(r'([+−-])\s*([$€£¥])\s*(?=\d)', r'\2\1', clean[subject.end():])
    fields = _TRADE_FIELDS.fullmatch(figures)
    if not fields or has_source_detail(title, _excerpt(row).replace('\ufe0f', '')):
        return None
    periods = [subject[k] for k in ('period', 'after', 'bracket') if subject[k]]
    if len(periods) > 1:
        return None
    country = subject['country'].lower().replace('.', '')
    area = _TRADE_COUNTRIES.get(country, subject['country'])
    series = (subject['series'] or subject['sector'] or '').lower()
    label = {'goods': 'בסחורות', 'merchandise': 'בסחורות', 'services': 'בשירותים',
             'goods and services': 'בסחורות ובשירותים', 'international': 'הבינלאומי',
             'total': 'הכולל', '': ''}[series]
    heading = 'מאזן הסחר' + (' ' + label if label else '') + ' של ' + area
    if periods:
        month, _, year = periods[0].partition(' ')
        heading += ' · ' + months[month[:3].lower()] + (' ' + year if year else '')
    if subject['stage']:
        stage = {'advance': 'אומדן ראשון', 'preliminary': 'ראשוני', 'final': 'סופי', 'flash': 'אומדן בזק'}
        heading += ' (' + stage[subject['stage'].lower()] + ')'
    parts = []
    for key, role in [('actual', 'בפועל'), ('forecast', 'צפי'), ('previous', 'קודם')]:
        if not (amount := fields[key]):
            continue
        if key == 'previous' and fields['revision']:
            role += ' (מתוקן)'
        unit = 'מיליון' if amount[-1].upper() == 'M' else 'מיליארד'
        currency = amount[0] if amount[0] in '$€£¥' else ''
        value = amount[len(currency):-1].strip().replace('−', '-')
        kind = subject['type'].lower()
        if (kind == 'deficit' and value.startswith('+')) or (kind == 'surplus' and value.startswith('-')):
            return None
        magnitude = value.lstrip('+-')
        deficit = value.startswith('-') or kind == 'deficit'
        direction = ('גירעון של ' if deficit else 'עודף של ') if Decimal(magnitude.replace(',', '')) else ''
        parts.append(f'{role} {direction}{currency}{magnitude} {unit}')
    return heading + ': ' + ' · '.join(parts)


def _trade_magnitudes(text):
    from news_analyst_routing import CONTROLS

    return [Decimal(value.replace(',', '').replace('−', '-')) *
            (1000 if unit.lower() in ('מיליארד', 'billion', 'b') else 1)
            for value, unit in _SHOWN_TRADE.findall(CONTROLS.sub('', text))]


def message_reason(row, text):
    """Test the content Telegram will show, excluding attribution and AI commentary."""
    title = row.get('title') or ''
    from news_event_evidence import quantified_issuer_forecast
    from news_quality import public_financial_terms
    from news_takeover_rejection import reversed_roles

    from news_macro_release_groups import regional_copy_matches

    from news_copy_evidence import copy_feedback
    from news_analyst_routing import CONTROLS

    shown = re.split(r'(?m)^\s*(?:מקור:|פורסם:|📣|משמעות אפשרית|פרשנות AI)', CONTROLS.sub('', text))[0]
    if copy_feedback(title, _excerpt(row), shown):
        return UNGROUNDED
    from news_fed_survey import survey_copy
    from news_quality import source_facts

    survey = survey_copy(row, source_facts(row))
    if survey and shown.strip().removeprefix('📰').strip() != survey:
        return UNGROUNDED
    trade = national_trade_copy(row)
    if trade and shown.strip().removeprefix('📰').strip() != trade:
        return UNGROUNDED
    if swiss_trade_copy(row) and _trade_magnitudes(title) != _trade_magnitudes(text):
        return UNGROUNDED
    if not regional_copy_matches(title, text):
        return UNGROUNDED
    if reversed_roles(title, text) or not public_financial_terms(text, title):
        return UNGROUNDED
    from news_confirmed_market_event import confirmed_market_event

    if (event := confirmed_market_event(title)) and event.status == 'staff_level_agreement':
        if not (re.search(r'הסכמ|הסכם', text)
                and re.search(r'דרג.{0,18}מקצועי|בדרג.{0,18}הצוות|צוותי?|ברמת הסגל', text)):
            return OMITTED
        if re.search(r'הכסף הועבר|המימון הועבר|ההלוואה הועברה|אושר.{0,25}בדירקטוריון|כבר קיבלה', text):
            return UNGROUNDED
    if quantified_issuer_forecast(title) and not re.search(
            r'תחזית|צופ(?:ה|ים|ות)|צפו(?:י|יה|יים|יות)|צפי|מעריכ|הערכ|יעד', text):
        return UNGROUNDED
    if re.search(r'\b(?:agrees? to|signed (?:an? |the )?agreement to)\s+(?:sell|acquire|buy|merge|divest)\b',
                 title, re.I) and re.search(r'השלי(?:ם|מה|מו) את (?:הרכישה|המכירה|המיזוג|העסקה)|העסקה הושלמה', text):
        return UNGROUNDED
    kind = release_type(title)
    if not kind:
        return None
    if reason := source_reason(row):
        return reason
    shown_values = _numbers(shown)
    reference = _excerpt(row)
    source_values = _numbers(reference)
    if not shown_values <= source_values:
        return UNGROUNDED
    known_changes = _basis_changes(reference)
    if known_changes and not _basis_changes(shown) <= known_changes:
        return UNGROUNDED
    for month, year in _PERIOD.findall(title):
        if not (re.search(rf'(?<!\w){year}(?!\w)', shown)
                and re.search(rf'(?<![א-ת])(?:ב)?{MONTHS[month.lower()]}(?![א-ת])', shown)):
            return OMITTED
    if quarter := _QUARTER.search(title):
        quarter_no = int(quarter[1]) if quarter[1] else ('first', 'second', 'third', 'fourth').index(quarter[2].lower())+1
        if not re.search(rf'\bQ{quarter_no}\b|רבעון\s+(?:{quarter_no}\b|ה?{_QUARTERS_HE[quarter_no-1]}\b)', shown, re.I):
            return OMITTED
        if (fiscal := re.search(r'\b(?:fiscal(?: year)?|fy)\s*(20\d{2})\b', title, re.I)) and fiscal[1] not in _DATED.findall(shown):
            return OMITTED
    if kind == 'numeric':
        return None if any(unit != 'bps' for _, unit in shown_values) and _HE_NUMERIC_FINDING.search(shown) else OMITTED
    dates = set(_DATED.findall(reference))
    if len(dates) == 1 and dates.isdisjoint(_DATED.findall(shown)):
        return OMITTED
    if not _existing_report_finding(reference) and (conclusion := _qualitative_conclusion(reference)):
        # Keep the report's uncertainty when it is the sole usable finding.
        # An approval-to-publish statement or AI commentary cannot stand in for it.
        detail = _HE_ATTRIBUTION.sub('', shown)
        assessments = {m.lastgroup for line in detail.splitlines() for clause in _SENTENCE_END.split(line)
                       if len(re.findall(r'[א-ת]+', clause)) >= 4
                       for m in _HE_ASSESSMENT.finditer(clause)}
        if not assessments:
            return OMITTED
        return None if assessments == {conclusion} else UNGROUNDED
    return None if shown_values & source_values or _HE_ACTION.search(shown) else OMITTED


def outbox_reason(cur, key, event_type, message):
    """Check a rendered legacy notice against its retained source record."""
    if event_type not in _KEYS or not enabled():
        return None
    parts = key.split(':')
    if len(parts) in (3, 4) and parts[0] == _KEYS[event_type] and parts[1].isdigit():
        row = cur.execute("SELECT title,provider,scope,source_facts_json FROM scanner_news WHERE id=?", (int(parts[1]),)).fetchone()
    elif len(parts) == 2 and parts[0] == 'position-news' and event_type == 'position_news':
        row = cur.execute("SELECT title,provider,source_facts_json FROM scanner_news WHERE fingerprint=?", (parts[1],)).fetchone()
    else:
        return None  # Canonical notices use their own retained event version.
    if not row:
        return None
    record = dict(row)
    if record.get('provider') == 'global_voices':
        from news_publication_gate import publication_decision

        verdict = publication_decision(cur, record, event_type, ())
        if verdict and verdict.disposition == 'hold':
            return verdict.reason
    return message_reason(record, message)
