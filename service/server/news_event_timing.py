"""Narrow source-only checks for secondary recaps and indirect issuer headlines.

Article publication timestamps are not proof of a filing/announcement date.
Only bind dates adjacent to the same named debtor and filing predicate. Do not
infer a date from unrelated history, a future hearing, or model-generated text.
"""
import re
from datetime import date
from dataclasses import dataclass
from decimal import Decimal

_YAHOO = {'yahoo_priority', 'scanner_yahoo'}
_BANKRUPTCY = r'(?:(?:has |have )?file[sd]?|seeks?|sought) (?:for )?(?:Chapter 11(?: bankruptcy)?|bankruptcy)(?: protection)?'
_ISSUER = r"[\w&.'’ -]{2,90}?"
_CUSTOMERS = r"[\w&.'’, -]{2,120}?"
_RELATION = r'(?:[\w-]+ ){0,3}?(?:supplier|vendor|distributor)'
_PROPER_DEBTOR = r"[A-Z][\w&.'’-]*(?: [A-Z][\w&.'’-]*){0,6}"
_MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July',
           'August', 'September', 'October', 'November', 'December')
_MONTH = r'(?:' + '|'.join(month + '|' + month[:3] + r'\.?' for month in _MONTHS) + r')'
_DATE = rf'(?:20\d{{2}}-\d{{2}}-\d{{2}}|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+20\d{{2}})?|\d{{1,2}}\s+{_MONTH}(?:,?\s+20\d{{2}})?)'
# Venue/jurisdiction is an adjunct to the filing, not part of the debtor.
# Keep the optional event date bound even when a court or place intervenes;
# do not consume a second independent event after a semicolon.
_VENUE = r'(?:in|at|with|before) (?:(?<!\w)(?:(?-i:[A-Z])\.){1,4}|[^.;!?\n]){1,100}?'
_DATE_TAIL = (rf'(?:,? {_VENUE})?(?:,? on (?P<when>{_DATE}))?'
              r'(?:,? (?:on|amid|after|following|under|over|as|due to|because of|according to|seeking) [^;!?]{1,150})?')
_UNNAMED_SUPPLIER = re.compile(
    rf"(?P<customers>{_CUSTOMERS})(?:['’]s)? {_RELATION} {_BANKRUPTCY}{_DATE_TAIL}\.?$",
    re.I)
_UNNAMED_RELATION_FIRST = re.compile(
    rf"(?:a |an |the )?{_RELATION} (?:to|of|for) {_CUSTOMERS} {_BANKRUPTCY}{_DATE_TAIL}\.?$", re.I)
_NAMED_SUPPLIER = re.compile(
    rf"(?P<debtor>{_ISSUER}), (?:an? |the )?{_RELATION}"
    rf" (?:to|of|for) {_CUSTOMERS}, {_BANKRUPTCY}{_DATE_TAIL}\.?$", re.I)
_NAMED_CUSTOMER_FIRST = re.compile(
    rf"(?i:{_CUSTOMERS}(?:['’]s)? {_RELATION}) (?P<debtor>{_PROPER_DEBTOR})"
    rf" (?i:{_BANKRUPTCY}{_DATE_TAIL})\.?$")
_UNRESOLVED_SUPPLIER = re.compile(
    rf"(?i:{_CUSTOMERS}(?:['’]s)? {_RELATION}) {_ISSUER} (?i:{_BANKRUPTCY}{_DATE_TAIL})\.?$")
_NAMED_FILING = re.compile(rf"(?P<debtor>{_ISSUER}) {_BANKRUPTCY}{_DATE_TAIL}\.?$", re.I)
_TRIAL_RECAP = re.compile(
    r"^.{2,95}?\b(?:cut|reduced|lowered|decreased)\b.{2,130}?\d+(?:\.\d+)?%"
    r" (?:in|during|over) (?:a |the |its )?(?:pivotal|clinical|registrational|phase [123I]{1,3})"
    r"(?: clinical)? (?:study|trial)\.?$", re.I)
_RELEASE = re.compile(r"\b(?:announces?|announced|reports?|reported|publishes?|published|releases?|released)\b", re.I)

# A publication timestamp alone cannot date a past-tense outlook change.
_RAISE = {'raised', 'raises', 'lifted', 'lifts', 'increased', 'increases', 'boosted', 'boosts'}
_LOWER = {'lowered', 'lowers', 'reduced', 'reduces', 'trimmed', 'trims'}
# Fiscal periods describe the forecast horizon, never the date of the action.
_SEP = r'[- ‐‑–]'
_YEAR = rf'(?:FY{_SEP}?(?:20\d{{2}}|\d{{2}})|(?:fiscal{_SEP}(?:year{_SEP})?)?20\d{{2}})'
_ORDINALS = ('first', 'second', 'third', 'fourth')
_QUARTER = rf"(?:fiscal{_SEP})?(?:Q[1-4]|(?:{'|'.join(_ORDINALS)}){_SEP}quarter)"
_LABEL = rf'(?:{_QUARTER}|quarterly|full{_SEP}year|annual)'
_PERIOD = rf'(?:{_LABEL}(?:{_SEP}{_YEAR})?|{_YEAR})'
_ACTION = re.compile(
    rf"\b(?P<verb>{'|'.join(sorted(_RAISE | _LOWER))}) "
    rf"(?:its )?(?:(?P<period>{_PERIOD}) )?"
    r"(?P<metric>revenue|sales|earnings|EPS|profit) (?:guidance|outlook|forecast)\b"
    rf"(?: for (?P<horizon>{_PERIOD})\b)?", re.I)
# Only a self-attributed clause can carry an issuer's announcement time.
# Keep the original subject and its ticker, and check the embedded date too.
_STATEMENT = re.compile(
    rf" (?:announced|said)(?: (?P<today>today)| on (?P<date>{_DATE}))?"
    r" (?:that )?it(?: has|['’]s)? (?:(?P<event_today>today) |"
    rf"on (?P<event_date>{_DATE}) )?$", re.I)
# A perfect auxiliary belongs to the predicate, not to the issuer.
# Preserve any intervening event-time phrase for the subject/statement parser.
_AUXILIARY = re.compile(r' (?:has|have)(?= (?:(?:today|just|now|this morning|this afternoon) )?$)', re.I)
# An explanation or attribution ends the fact. Its dates cannot date the revision.
_ADJUNCT = re.compile(
    r',? (?:as|amid|after|on the back of|because of|due to|driven by|citing|according to|'
    r'on (?=\w+ demand\b))\b\s*\S', re.I)
_SUBJECT = re.compile(
    rf'^(?:(?:on (?P<date>{_DATE})|(?P<today>today)),? |(?P<dateline>{_DATE})\s*[,—–-]+\s*)?'
    r"(?P<issuer>[\w&.’'-]+(?: [\w&.’'-]+){0,9}?)(?:,? Inc\.?)?"
    r"(?: \((?:NASDAQ: ?|NYSE: ?)?(?P<symbol>[A-Z.\-]{1,12})\))?"
    rf'(?: (?:on (?P<before>{_DATE})|(?P<relative>today|just|now|this morning|this afternoon)))?,? $',
    re.I)
_NARRATION = re.compile(
    r'\b(?:why|how|when|where|that|revisit\w*|explain\w*|review\w*|analysts?|'
    r'look(?:s|ing)? back|previously|last|in|on|after|before|has|have|today)\b', re.I)


# Strip only a verified wire's location banner. Do not consume dates,
# company identifiers, or narrative before the issuer.
_WIRE_LOCATION = re.compile(
    r"^[A-Z][A-Z.'’ -]{1,48}(?:, [A-Za-z.]{2,18})? *(?:--|—) *\(BUSINESS WIRE\) *(?:--|—) *")


def guidance_claim(title):
    """Select claims before evaluating tense, amounts or supporting evidence."""
    return _ACTION.search(' '.join(title.split()))


# Parse amounts once for both titles and leads. Infer shared units within
# a range only, never borrow units or figures from a different source.
_CURRENCY = r'USD |EUR |[$€£]'
_DIGITS = r'\d+(?:,\d{3})*(?:\.\d+)?'
_UNIT = r'%| ?(?:billion|million|bn|[mb])\b'
_NUMBER = re.compile(rf'(?P<currency>{_CURRENCY})?(?P<n>{_DIGITS})(?P<unit>{_UNIT})?', re.I)
_BAND_SEPARATOR = r' and | *[-–—] *'
_RANGE = re.compile(rf' to |{_BAND_SEPARATOR}', re.I)
_SCALE = {'billion': 9, 'bn': 9, 'b': 9, 'million': 6, 'm': 6}


def _values(text):
    parts = _RANGE.split(text, maxsplit=1)
    numbers = [_NUMBER.fullmatch(part) for part in parts]
    if not all(numbers):
        return None
    currency = next((n['currency'] for n in numbers if n['currency']), '')
    unit = numbers[-1]['unit'] or ''
    values = []
    for n in numbers:
        code = (n['currency'] or currency).strip().upper()
        scale = (n['unit'] or unit).strip().lower()
        kind = '%' if scale == '%' else {'$': 'USD', '€': 'EUR', '£': 'GBP'}.get(code, code)
        values.append((kind, Decimal(n['n'].replace(',', '')).scaleb(_SCALE.get(scale, 0))))
    if len(values) == 2 and (values[0][0] != values[1][0] or values[0][1] > values[1][1]):
        return None
    return tuple(values)


# Keep action time inside the fact. Neither a reason nor a comparison
# can supply a missing date for the current revision.
_SCALAR = rf'(?:{_CURRENCY})?{_DIGITS}(?:{_UNIT})?'
_PAIR = rf'{_SCALAR}(?:{_RANGE.pattern}){_SCALAR}'
_BAND = rf'(?:{_PAIR}|{_SCALAR})'
# Reserve "to" for the role boundary unless four endpoints establish two
# ranges. This preserves the existing "from point to low to high" reading.
_PRIOR = rf'(?:{_PAIR}(?= to {_PAIR})|{_SCALAR}(?:(?:{_BAND_SEPARATOR}){_SCALAR})?)'
_TERMS = re.compile(
    rf'(?P<today> today\b)?(?: from (?P<prior>{_PRIOR})(?= to ))?'
    rf'(?: (?P<mode>to between|between|to|by) (?:a range of )?(?P<amount>{_BAND})'
    rf'(?: from (?P<previous>{_BAND}))?)?'
    rf'(?: (?:on )?(?P<when>{_DATE})| (?P<post>today))?', re.I)
_COMPARISON = re.compile(
    rf',? (?P<kind>up from|down from|compared with|compared to|versus) (?P<value>{_BAND})', re.I)
_STOP = re.compile(r'[.!?;](?:\s|$)')


@dataclass(frozen=True)
class _Horizon:
    kind: str
    year: int | None
    quarter: int | None


def _horizon(period):
    """Normalize only an already matched forecast period, never an event date."""
    text = re.sub(_SEP, ' ', period.casefold())
    year = re.search(r'\d{2}$', text)
    quarter = re.match(_QUARTER, text, re.I)
    number = None
    if quarter:
        label = quarter[0].removeprefix('fiscal ').split()[0]
        number = int(label[1]) if label.startswith('q') else _ORDINALS.index(label) + 1
    kind = 'quarter' if quarter or text.startswith('quarterly') else 'year'
    return _Horizon(kind, 2000 + int(year[0]) if year else None, number)


@dataclass(frozen=True)
class _Revision:
    issuer: str
    symbol: str | None
    metric: str
    raised: bool
    current: bool
    amount: tuple | None
    periods: tuple[_Horizon, ...]


def _periods_agree(periods):
    kinds, years, quarters = set(), set(), set()
    for period in periods:
        kinds.add(period.kind)
        if period.year is not None:
            years.add(period.year)
        if period.quarter is not None:
            quarters.add(period.quarter)
    return len(kinds) <= 1 and len(years) <= 1 and len(quarters) <= 1


def _symbols_agree(row, *symbols):
    """Compare every explicit symbol with the assigned record, never override it."""
    def canonical(value):
        return value.strip().upper().replace('.', '-')

    explicit = [s for s in (*symbols, row.get('ticker')) if s]
    if any(not isinstance(s, str) or not s.strip() for s in explicit):
        return False
    known = {canonical(s) for s in explicit}
    if len(known) > 1:
        return False
    # Yahoo intake has related symbols before separate per-ticker rows exist.
    for key in ('tickers', 'provider_tickers'):
        related = row.get(key)
        if known and isinstance(related, (list, tuple)) and related:
            if not known.intersection(canonical(s) for s in related if isinstance(s, str)):
                return False
    return True


def _direction_agrees(amount, prior, raised):
    """Compare like endpoints. A point is a band with identical endpoints."""
    if amount[0][0] != prior[0][0]:
        return False
    low, high = amount[0][1], amount[-1][1]
    old_low, old_high = prior[0][1], prior[-1][1]
    if (low, high) == (old_low, old_high):
        return False
    if raised:
        return low >= old_low and high >= old_high
    return low <= old_low and high <= old_high


def _revision(change, published):
    if not change:
        return None
    text = change.string
    prefix = text[:change.start()]
    announcement = change['verb'].lower().endswith('s')
    if not announcement:
        prefix = _AUXILIARY.sub('', prefix, count=1)
    statement = _STATEMENT.search(prefix)
    if statement:
        prefix = prefix[:statement.start()] + ' '
    subject = _SUBJECT.fullmatch(prefix)
    if not subject or _NARRATION.search(subject['issuer']):
        return None
    terms = _TERMS.match(text, change.end())
    raised = change['verb'].lower() in _RAISE
    amount = _values(terms['amount']) if terms['amount'] else None
    mode = (terms['mode'] or '').lower()
    if 'between' in mode and (not amount or len(amount) != 2):
        return None
    if terms['prior'] and terms['previous']:
        return None
    baseline = terms['prior'] or terms['previous']
    prior = _values(baseline) if baseline else None
    if (terms['amount'] and not amount) or (baseline and not (amount and prior)):
        return None
    pos = terms.end()
    comparison = _COMPARISON.match(text, pos)
    if comparison:
        kind = comparison['kind'].lower()
        if kind in ('up from', 'down from') and raised != (kind == 'up from'):
            return None
        previous = _values(comparison['value'])
        if not previous or (kind in ('up from', 'down from') and prior and previous != prior):
            return None
        prior = prior or previous
    elif pos < len(text) and not (_STOP.match(text, pos) or _ADJUNCT.match(text, pos)):
        return None
    if mode == 'by':
        amount = None  # A delta is not a target.
    if amount and prior and not _direction_agrees(amount, prior, raised):
        return None
    dates = [d for d in (subject['date'], subject['before'], terms['when']) if d]
    relative = subject['today'] or subject['relative'] or terms['today'] or terms['post']
    if statement:
        dates.extend(d for d in (statement['date'], statement['event_date']) if d)
        relative = relative or statement['today'] or statement['event_today']
    if not published and (dates or relative or subject['dateline']):
        return None
    if any(_date(d, published) != published for d in dates):
        return None
    if subject['dateline'] and _date(subject['dateline'], published) != published:
        return None
    current = bool(dates or relative or announcement)
    periods = tuple(_horizon(p) for p in (change['period'], change['horizon']) if p)
    return _Revision(subject['issuer'].casefold(), subject['symbol'], change['metric'].lower(),
                     raised, current, amount, periods)


def _guidance_evidence(match, row, excerpts):
    from news_events.yahoo_press_release import SOURCE_KIND, WIRES

    try:
        stamp = row.get('published_at')
        published = date.fromisoformat(str(stamp)[:10]) if stamp else None
    except ValueError:
        return False
    publisher = str(row.get('original_publisher') or row.get('publisher') or '').strip().casefold()
    wire = row.get('source_kind') == SOURCE_KIND or publisher in WIRES
    if wire and (not published or not _verified_wire(row)):
        return False

    headline = _revision(match, published)
    if not headline:
        return False
    leads = {' '.join(value.split()) for value in excerpts if value and value.strip()}
    records = [headline]
    for lead in leads:
        if wire and publisher == 'business wire':
            lead = _WIRE_LOCATION.sub('', lead, count=1)
        evidence = _revision(guidance_claim(lead), published)
        if not evidence or not evidence.current:
            return False
        records.append(evidence)
    if not _symbols_agree(row, *(r.symbol for r in records)):
        return False
    if len({(r.issuer, r.metric, r.raised) for r in records}) != 1:
        return False
    if len({r.amount for r in records if r.amount}) > 1:
        return False
    if not _periods_agree(p for r in records for p in r.periods):
        return False
    return bool(leads) or (not wire and headline.current)


def _verified_wire(row):
    from urllib.parse import urlsplit
    from news_events.yahoo_press_release import HOST, SOURCE_KIND, WIRES
    from news_source_links import safe_source_url
    return (row.get('source_kind') == SOURCE_KIND
            and str(row.get('original_publisher') or row.get('publisher') or '').strip().casefold() in WIRES
            and urlsplit(safe_source_url(row.get('url') or '')).hostname == HOST)


def _supplier_bankruptcy(title):
    title = ' '.join(str(title or '').split())
    # Named relation-first ("supplier to X") is deliberately not guessed from
    # the customer list. It needs a separately bound debtor in the headline.
    for pattern in (_NAMED_SUPPLIER, _NAMED_CUSTOMER_FIRST):
        if match := pattern.fullmatch(title):
            return match['debtor'], match
    for pattern in (_UNNAMED_SUPPLIER, _UNNAMED_RELATION_FIRST, _UNRESOLVED_SUPPLIER):
        if match := pattern.fullmatch(title):
            return '', match
    return None, None


def supplier_bankruptcy_subject(title):
    """Return named debtor, empty when unnamed, None for other headline forms."""
    return _supplier_bankruptcy(title)[0]


def clinical_trial_recap(title):
    """A completed-trial result may be a newly verified primary release."""
    return bool(_TRIAL_RECAP.fullmatch(title) and not _RELEASE.search(title))


def _date(value, published):
    try:
        return date.fromisoformat(value)
    except ValueError:
        pass
    words = re.sub(r'[.,]', '', value).split()
    if len(words) < 2:
        return None
    if words[0].isdigit():
        words[0], words[1] = words[1], words[0]
    month = next((i for i, name in enumerate(_MONTHS, 1)
                  if words[0].casefold() in (name.casefold(), name[:3].casefold())), None)
    if not month:
        return None
    try:
        day = int(re.sub(r'(?:st|nd|rd|th)$', '', words[1], flags=re.I))
        year = int(words[2]) if len(words) > 2 else published.year
        found = date(year, month, day)
        # Infer an omitted year only around the civil-year boundary; an
        # unrelated future month is not evidence of retrospective timing.
        if len(words) == 2 and month >= 11 and published.month <= 2:
            found = date(year - 1, month, day)
        return found
    except ValueError:
        return None


def _dated_filing_is_old(debtor, excerpt, published_at, title_date=None):
    try:
        published = date.fromisoformat(str(published_at)[:10])
    except ValueError:
        return False
    # Bind the date to the same actor and filing, not to a hearing or another
    # company's historic restructuring mentioned in the article.
    filing = re.compile(
        rf"(?<!\w){re.escape(debtor)}(?=\W|$)"
        rf"(?: and its parent(?: company)?)? (?:has )?filed "
        rf"(?:for (?:Chapter 11(?: bankruptcy)?|bankruptcy)(?: protection)?|(?:voluntary )?petitions?)"
        rf"(?: {_VENUE})?(?: on)? (?P<when>{_DATE})(?![\w-])", re.I)
    dates = [_date(m['when'], published) for m in filing.finditer(excerpt[:2000])]
    if title_date:
        dates.append(_date(title_date, published))
    # If the source reports a more recent distinct filing too, don't suppress
    # it by silently choosing the old date. Date-only evidence cannot prove
    # an exact six-hour age; use a conservative two-calendar-day minimum.
    return bool(dates and all(d is not None and (published - d).days >= 2 for d in dates))


_DIVIDEND_ACTION = re.compile(
    r'\b(?:(?P<up>raise[sd]|boosts|boosted|increase[sd]|hike[sd])|'
    r'(?P<down>cuts?|reduce[sd]|lowers|lowered)|declare[sd]|announce[sd]) '
    r'(?:(?:its|a|the|regular|special|cash|common|stock) ){0,4}'
    r'(?:(?P<frequency>quarterly|annual|monthly|semiannual) )?(?:cash |common stock )?'
    r'dividend\b(?! (?:yield|growth|forecast|policy|payout ratio|streak|outlook)\b)', re.I)
_DIVIDEND_PERCENT = re.compile(r'(?: (?:by )?\d+(?:\.\d+)?(?:%| percent\b))?', re.I)
# Bind comparison words to the immediately following prior payout only.
# Direction and money roles are independent: "previously" asserts no change sign.
_DIVIDEND_ROLE = re.compile(
    r',? (?:'
    r'(?P<role>to|of|at|by)|'
    r'(?:(?:an? )?(?:(?P<up>up|increase|rise|hike|boost)|'
    r'(?P<down>down|decrease|reduction|cut|drop)) )?'
    r'(?:(?:(?:from|over) )?(?:the )?(?:previous|prior)'
    r'(?: (?:(?P<frequency>quarterly|annual|monthly|semiannual) )?(?:dividend|payout|rate) of)?|'
    r'previously|from|(?P<over>over))'
    r') (?=[$€£¥\d]|\.\d|[A-Z]{1,3}\$|[A-Z]{3} [.\d])', re.I)
# Only adjacent, explicitly denominated amounts are comparable. A comma
# followed by digits belongs to a complete thousands group or is ambiguous.
_DIVIDEND_MONEY = re.compile(
    r'(?:(?P<prefix>[A-Z]{0,3}\$|€|£|¥|[A-Z]{3}) *)?'
    r'(?P<value>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)'
    r'(?![\d%]|[.,]\d)'
    r'(?: *(?P<unit>¢|(?:(?:U\.?S\.?|euro|Canadian) )?cents?\b|'
    r'(?:(?:U\.?S\.?|Canadian) )?dollars?\b|USD\b|CAD\b|EUR\b|GBP\b|AUD\b))?'
    r'(?!\w|¢)(?: (?:per|a) (?:common )?share)?', re.I)
_DIVIDEND_TIME = re.compile(rf'(?:,? (?:on (?P<when>{_DATE})|(?P<today>today)))?', re.I)
_BOARD = re.compile(r"(?:(?:its|the) board(?: of directors)?)(?: has)? $", re.I)
_HISTORY = re.compile(r'\b(?:(?:this|last) year|in 20\d\d|\d+ (?:straight |consecutive )?years)\b', re.I)


@dataclass(frozen=True)
class _DividendAmount:
    currency: str
    value: Decimal


def _dividend_amount(match):
    # Treat unqualified dollars and cents alike in this US equity feed.
    # Never convert currencies or infer a per-share amount from a percentage.
    prefix = (match['prefix'] or '').upper()
    unit = (match['unit'] or '').upper().replace('.', '')
    if not prefix and not unit:
        return None
    currencies = {'$': 'USD', 'US$': 'USD', '€': 'EUR', '£': 'GBP', '¥': 'JPY',
                  'C$': 'CAD', 'CA$': 'CAD', 'A$': 'AUD', 'AU$': 'AUD'}
    currency = currencies.get(prefix, prefix)
    cents = unit == '¢' or unit.endswith(('CENT', 'CENTS'))
    if unit:
        qualifier = unit.split()[0]
        suffix = {'US': 'USD', 'CANADIAN': 'CAD', 'EURO': 'EUR'}.get(qualifier, qualifier)
        if qualifier in {'CENT', 'CENTS', '¢', 'DOLLAR', 'DOLLARS'}:
            suffix = currency or 'USD'
        if currency and currency != suffix:
            return None
        currency = suffix
    value = Decimal(match['value'].replace(',', ''))
    return _DividendAmount(currency, value / 100 if cents else value)


@dataclass(frozen=True)
class _Dividend:
    issuer: str
    symbol: str | None
    frequency: str
    direction: int | None  # None = unspecified, zero = explicitly unchanged
    amount: _DividendAmount | None
    prior: _DividendAmount | None
    dates: tuple[date | None, ...]
    fresh_language: bool


def _dividend_terms(text, action):
    # Parse adjacent terms by their roles, independent of reporting order.
    pos = _DIVIDEND_PERCENT.match(text, action.end()).end()
    values = {}
    direction = 1 if action['up'] else -1 if action['down'] else None
    while role := _DIVIDEND_ROLE.match(text, pos):
        if role['over'] and not (role['up'] or role['down']):
            break  # Bare "over" can describe a bound, not a prior payment.
        label = (role['role'] or 'prior').lower()
        key = {'prior': 'prior', 'by': 'delta'}.get(label, 'current')
        if (role['frequency'] and action['frequency']
                and role['frequency'].lower() != action['frequency'].lower()):
            return None
        money = _DIVIDEND_MONEY.match(text, role.end())
        if not money or key in values:
            return None
        if role['up'] or role['down']:
            hint = 1 if role['up'] else -1
            if direction not in (None, hint):
                return None
            direction = hint
        amount = _dividend_amount(money)
        if amount is None:
            return None
        values[key] = amount
        pos = money.end()
    # A change in cents is not the new payout. Check it only when the
    # source provides enough monetary terms, never synthesize a missing leg.
    current, prior, delta = values.get('current'), values.get('prior'), values.get('delta')
    if len({amount.currency for amount in values.values()}) > 1:
        return None
    if prior is not None:
        if current is None:
            return None
        if delta and abs(current.value - prior.value) != delta.value:
            return None
        change = (current.value > prior.value) - (current.value < prior.value)
        if direction not in (None, change):
            return None
        direction = change
    return current, prior, direction, _DIVIDEND_TIME.match(text, pos)


def _dividend_claim(text, published):
    """Bind time to the declaration predicate, never to record/payment clauses."""
    action = _DIVIDEND_ACTION.search(text)
    if not action:
        return None
    prefix = text[:action.start()]
    if _BOARD.search(prefix):
        prefix = _BOARD.sub('it ' if re.search(r'\b(?:said|announced)\b', prefix, re.I) else '', prefix)
    statement = _STATEMENT.search(prefix)
    if statement:
        prefix = prefix[:statement.start()] + ' '
    subject = _SUBJECT.fullmatch(_AUXILIARY.sub('', prefix))
    if not subject or _NARRATION.search(subject['issuer']):
        return None
    issuer = re.sub(r' (?:incorporated|corporation|corp\.?|ltd\.?)$', '', subject['issuer'].casefold())
    parsed = _dividend_terms(text, action)
    if parsed is None:
        return None
    amount, prior, direction, terms = parsed
    dates = []
    for part in (subject, statement, terms):
        if part:
            for name, value in part.groupdict().items():
                if value and name in ('date', 'before', 'event_date', 'when'):
                    dates.append(_date(value, published) if published else None)
                if value and name in ('today', 'event_today'):
                    dates.append(published)
    # A relative past interval contradicts a same-day claim even when the
    # publication is new. Never derive a calendar date from a vague interval.
    if re.match(rf' (?:yesterday|last (?:week|month|year)|in {_MONTH}|\d+ (?:days|weeks|months) ago)\b',
                text[terms.end():], re.I):
        dates.append(None)
    relative = (subject['relative'] or '').casefold()
    if relative in ('today', 'this morning', 'this afternoon'):
        dates.append(published)
    immediate = bool(relative or subject['today'] or terms['today'] or
                     (statement and (statement['today'] or statement['event_today'])))
    return _Dividend(issuer, subject['symbol'], (action['frequency'] or '').lower(),
                     direction, amount, prior, tuple(dates), immediate)


def _dividend_recap(row, title, excerpts):
    title = ' '.join(title.split())
    action = _DIVIDEND_ACTION.search(title)
    if not action:
        return False
    try:
        published = date.fromisoformat(str(row.get('published_at'))[:10])
    except ValueError:
        published = None
    claim = _dividend_claim(title, published)
    if not claim:
        return (_dividend_terms(title, action) is None
                or bool(re.search(r'\b(?:just|today|now)\b', title[:action.start()], re.I)))
    tail = title[action.end():]
    comparison = re.search(r'\b(?:but|while|versus|compared)\b', tail, re.I)
    first_clause = tail[:comparison.start()] if comparison else tail
    if not claim.fresh_language and not claim.dates and _HISTORY.search(first_clause):
        return False  # Existing streak / explicitly period-framed analysis rules apply.
    historical = bool(comparison and not claim.fresh_language and published and claim.dates
                      and all(d and d < published for d in claim.dates))
    facts = [claim]
    for excerpt in set(filter(None, excerpts)):
        body = ' '.join(excerpt.split())
        if _verified_wire(row):
            body = _WIRE_LOCATION.sub('', body)
        # Preserve month and issuer abbreviations when splitting evidence.
        body = re.sub(rf'\b({_MONTH}|Inc|Corp|Ltd)\.(?= )', r'\1', body, flags=re.I)
        for sentence in _STOP.split(body):
            if not _DIVIDEND_ACTION.search(sentence):
                continue
            fact = _dividend_claim(sentence, published)
            if not fact:
                return True
            if fact.issuer != claim.issuer:
                # A separately named peer in a comparison cannot date our issuer.
                if (comparison and fact.issuer and re.search(
                        rf'(?<!\w){re.escape(fact.issuer)}(?!\w)', tail[comparison.end():], re.I)
                        and (not fact.symbol or fact.symbol.upper() != str(row.get('ticker')).upper())):
                    continue
                return True
            facts.append(fact)
    if not _symbols_agree(row, *(f.symbol for f in facts)):
        return True
    for values in ({f.direction for f in facts if f.direction is not None},
                   {f.amount for f in facts if f.amount is not None},
                   {f.prior for f in facts if f.prior is not None},
                   {f.frequency for f in facts if f.frequency}):
        if len(values) > 1:
            return True
    dates = [d for f in facts for d in f.dates]
    if dates:
        expected = claim.dates[0] if historical else published
        return not expected or any(d != expected for d in dates)
    # An undated present-tense bulletin is distinct from a retrospective.
    return claim.fresh_language or action[0].split()[0].casefold() not in {
        'raises', 'boosts', 'increases', 'hikes', 'cuts', 'reduces', 'lowers', 'declares', 'announces'}


# A fresh valuation is not evidence of a fresh close. Only compare named
# completion events, never the date of a later article or earnings release.
_CLOSE = re.compile(r'\b(?:close[sd]|complete[sd]|finalize[sd])\b', re.I)
_DEAL_NOUN = re.compile(r'\b(?:acquisition|merger|takeover|deal|buyout)\b', re.I)
_DEAL_BASIS = r'(?:enterprise[- ]value|EV|equity[- ]value)'
_DEAL_NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_DEAL_CURRENCY = r'(?:[A-Z]{1,3}\$|[$€£]|USD|EUR|GBP|CAD|AUD)'
_DEAL_SCALE = r'(?:million|billion|bn|mn|[mb])'
_DEAL_PRICE = rf'{_DEAL_CURRENCY} *{_DEAL_NUMBER}(?:[- ]?{_DEAL_SCALE})?(?!\w|[.,]\d)'
_DEAL_TERMS = (rf'(?:(?:an? )?{_DEAL_BASIS} of )?(?:(?:approximately|about|roughly|around) )?{_DEAL_PRICE}'
               rf'(?: (?:in )?{_DEAL_BASIS}\b| (?:per|a) share\b)?')
_DEAL_PARTIES = re.compile(
    rf' (?:its |the )?(?:(?P<price>{_DEAL_TERMS}) )?'
    r'(?:(?:acquisition|merger|takeover|deal|buyout) (?:of|with|to acquire|to buy) '
    r'(?P<after>[\w&’\'-]+(?: [\w&’\'-]+){0,6}?)|'
    r'(?P<before>[\w&’\'-]+(?: [\w&’\'-]+){0,6}?) (?:acquisition|merger|takeover|deal|buyout))'
    r'(?=$|[.,;:!?—]| (?:today|on|for|in|last|yesterday|after|and|as|but|here|this|valued|worth)\b)', re.I)
_CLOSE_TIME = re.compile(
    rf',? (?:(?:(?:on|as of) )?(?P<date>{_DATE})(?![\w-])|(?P<today>today)\b)', re.I)
_DEAL_LABEL = r'(?:transaction|acquisition|merger|takeover|deal|buyout)'
_CLOSE_VALUE = re.compile(
    rf',? (?:for |(?:was |is )?(?:valued at |worth )|(?:has |had |with )(?:an? )?|'
    rf'an? {_DEAL_LABEL} (?:worth |valued at ))(?P<price>{_DEAL_TERMS})', re.I)
# Require the transaction noun after an appositive price. A nearby
# financing round or revenue estimate is not acquisition consideration.
_CLOSE_APPOSITIVE = re.compile(
    rf',? (?:in )?an? (?P<price>{_DEAL_TERMS}) {_DEAL_LABEL}\b', re.I)
_DEAL_REFERENCE = re.compile(
    rf'^(?:(?:on (?P<date>{_DATE})|(?P<today>today)),? )?'
    rf'(?:the|this) (?:(?P<price>{_DEAL_TERMS}) )?{_DEAL_LABEL}\b'
    r'(?: (?:of|with) (?P<target>[\w&’\'-]+(?: [\w&’\'-]+){0,6}?)(?= (?:was|has|closed|completed|finalized)\b))?'
    r'(?P<action> (?:was |has been |has )?(?:(?:officially|formally|successfully) )?'
    r'(?:closed|completed|finalized)\b)?', re.I)
_DEAL_UNITS = re.compile(
    rf'(?P<currency>{_DEAL_CURRENCY}) *(?P<number>{_DEAL_NUMBER})(?:[- ]?(?P<scale>{_DEAL_SCALE}))?', re.I)


def _deal_amount(terms):
    """Compare only explicit consideration on the same basis, without FX."""
    amount = _DEAL_UNITS.search(terms)
    currency = amount['currency'].upper()
    currency = {'$': 'USD', 'US$': 'USD', '€': 'EUR', '£': 'GBP',
                'C$': 'CAD', 'CA$': 'CAD', 'A$': 'AUD', 'AU$': 'AUD'}.get(currency, currency)
    value = Decimal(amount['number'].replace(',', ''))
    scale = (amount['scale'] or '').lower()
    if scale:
        value *= 10**9 if scale.startswith('b') else 10**6
    basis = 'total'
    if re.search(r'\b(?:enterprise|EV)\b', terms, re.I):
        basis = 'enterprise'
    elif re.search(r'\bequity\b', terms, re.I):
        basis = 'equity'
    elif terms.lower().endswith(' share'):
        basis = 'per_share'
    return basis, currency, value


def _closing_terms(text, pos, published, *, closing=True):
    # Look only immediately after the closing predicate. A payment date,
    # earnings figure or subsequent valuation cannot date the close.
    dates, amounts = [], []
    for _ in range(3):
        if closing and (when := _CLOSE_TIME.match(text, pos)):
            dates.append(_date(when['date'], published) if published and when['date'] else published)
            pos = when.end()
        elif price := _CLOSE_VALUE.match(text, pos) or _CLOSE_APPOSITIVE.match(text, pos):
            amounts.append(_deal_amount(price['price']))
            pos = price.end()
        else:
            break
    if closing and re.match(rf' (?:in (?:{_MONTH}|20\d\d)|last|yesterday|on|this week|{_MONTH})\b',
                            text[pos:], re.I):
        dates.append(None)
    return dates, amounts


@dataclass(frozen=True)
class _Closing:
    parties: tuple[str, str]
    symbol: str
    dates: list[date | None]
    amounts: list[tuple[str, str, Decimal]]


def _close_fact(text, published):
    action = _CLOSE.search(text)
    if not action or not _DEAL_NOUN.search(text[action.end():action.end()+130]):
        return None
    prefix = text[:action.start()]
    statement = _STATEMENT.search(prefix)
    if statement:
        # The statement can report a prior closing. Only the embedded
        # action's time is evidence, never the announcement time.
        prefix = prefix[:statement.start()] + ' '
    subject = _SUBJECT.fullmatch(_AUXILIARY.sub('', prefix))
    parties = _DEAL_PARTIES.match(text, action.end())
    if not subject or not parties or _NARRATION.search(subject['issuer']):
        return None
    dates, amounts = _closing_terms(text, parties.end(), published)
    if parties['price']:
        amounts.append(_deal_amount(parties['price']))
    issuer = re.sub(r' (?:incorporated|corporation|corp)$', '', subject['issuer'].casefold())
    target = (parties['after'] or parties['before']).casefold()
    if statement:
        if statement['event_date']:
            dates.append(_date(statement['event_date'], published) if published else None)
        if statement['event_today']:
            dates.append(published)
    else:
        dates.extend(_date(d, published) if published else None
                     for d in (subject['date'], subject['before']) if d)
        if subject['today'] or (subject['relative'] or '').casefold().startswith(('today', 'this ')):
            dates.append(published)
    return _Closing((issuer, target), (subject['symbol'] or '').upper(), dates, amounts)


def _deal_recap(row, title, excerpts):
    from datetime import datetime, timezone

    title = ' '.join(title.split())
    action = _CLOSE.search(title)
    if not action or not _DEAL_NOUN.search(title[action.end():action.end()+130]):
        return False
    immediate = re.search(r'\b(?:just|now|today)\b', title[:action.start()], re.I)
    analysis = re.search(r"\b(?:here['’]s|valuation|what I|what it means|worth|should you)\b", title, re.I)
    try:
        instant = datetime.fromisoformat(str(row.get('published_at')).replace('Z', '+00:00'))
        published = instant.astimezone(timezone.utc).date() if instant.tzinfo else None
    except ValueError:
        published = None
    claim = _close_fact(title, published)
    if not claim:
        return bool(immediate)
    dates, amounts = claim.dates.copy(), claim.amounts.copy()
    historical = bool(not immediate and analysis and dates
                      and all(d and published and d < published for d in dates))
    symbols = {claim.symbol} if claim.symbol else set()
    for body in set(filter(None, excerpts)):
        body = ' '.join(body.split())
        if _verified_wire(row):
            body = _WIRE_LOCATION.sub('', body)
        body = re.sub(rf'\b({_MONTH}|Inc|Corp|Ltd)\.(?= )', r'\1', body, flags=re.I)
        # Resolve "the transaction" within one source only. Never borrow
        # evidence from a different buyer/target or a neighbouring excerpt.
        same, named, matched = True, False, False
        for sentence in _STOP.split(body):
            ref = _DEAL_REFERENCE.match(sentence)
            if ref:
                if ref['target']:
                    same = ref['target'].casefold() == claim.parties[1]
                if same:
                    if ref['price']:
                        amounts.append(_deal_amount(ref['price']))
                    times, prices = _closing_terms(sentence, ref.end(), published, closing=bool(ref['action']))
                    if ref['action'] and (ref['date'] or ref['today']):
                        times.append(_date(ref['date'], published) if published and ref['date'] else published)
                    dates.extend(times)
                    amounts.extend(prices)
                continue
            if re.match(r'^(?:another|a separate|an unrelated|the other) (?:transaction|deal|merger|acquisition)\b',
                        sentence, re.I):
                same = False
                continue
            if not (_CLOSE.search(sentence) and _DEAL_NOUN.search(sentence)):
                if _DEAL_NOUN.search(sentence) or re.search(r'\btransaction\b', sentence, re.I):
                    same = False
                continue
            fact = _close_fact(sentence, published)
            if not fact:
                return True
            named = True
            same = fact.parties == claim.parties
            if not same:
                continue
            matched = True
            if fact.symbol:
                symbols.add(fact.symbol)
            dates.extend(fact.dates)
            amounts.extend(fact.amounts)
        if named and not matched:
            return True
    by_basis = {}
    for basis, currency, value in amounts:
        if by_basis.setdefault(basis, (currency, value)) != (currency, value):
            return True
    # A feed ticker may designate the acquired company, not the buyer.
    if len(symbols) > 1:
        return True
    if dates:
        expected = dates[0] if historical else published
        return not expected or any(d != expected for d in dates)
    return bool(immediate or analysis or action[0].lower().endswith('ed'))


# Nominal corporate actions embedded in a valuation headline are context,
# not evidence of a new declaration, a signed deal or a completed acquisition.
_VALUE_VIEW = re.compile(
    r"\b(?:valuations?|fair value|undervalued|overvalued|worth buying|attractive entry point)\b", re.I)
_ACTION_CONTEXT = re.compile(
    r"\b(?:dividend (?:raise|hike|increase|cut)|(?:deal|merger|takeover) (?:talks?|rumou?rs?)|"
    r"(?:proposed|potential|possible|pending) (?:joint )?(?:bid|acquisition|merger|takeover)|"
    r"(?:takeover|buyout|acquisition) (?:proposal|offer|bid)|share (?:repurchase|buyback) program)\b", re.I)
_ACTION_OBJECT = (
    r"(?:a |an |the |its |new |quarterly |cash |binding |revised |joint |higher |final |definitive |"
    r"(?:US)?[$£€]\d+(?:\.\d+)?(?:\s*(?:million|billion|bn|mn|m|b))? ){0,6}"
    r"(?P<object>dividend|offer|bid|merger|deal|takeover|acquisition|agreement|buyback)\b")
_NEW_ACTION = re.compile(
    r"\b(?:announces?|declares?|raises?|cuts?|increases?|launches?|submits?|rejects?|accepts?|"
    r"approves?|signs?|completes?|withdraws?|revises?) " + _ACTION_OBJECT, re.I)
_ANNOUNCED_ACTION = re.compile(
    r"(?:announced|declared|raised|cut|increased|launched|submitted|rejected|accepted|approved|"
    r"signed|completed|withdrew|revised) " + _ACTION_OBJECT, re.I)


def _action_family(label):
    label = label.lower()
    if label.startswith('dividend'):
        return 'dividend'
    if label.startswith(('share ', 'buyback')):
        return 'repurchase'
    return 'deal'


def _valuation_context(title, excerpts):
    families = {_action_family(m[0]) for m in _ACTION_CONTEXT.finditer(title)}
    if not families or not _VALUE_VIEW.search(title):
        return False
    if any(_action_family(action['object']) in families for action in _NEW_ACTION.finditer(title)):
        return False
    # Only a matching announcement by the subject can disambiguate a
    # nominal title. The ordinary freshness and admission gates still apply.
    for body in filter(None, (title, *excerpts)):
        for sentence in re.split(r'[!?;\n]|\.\s+', body):
            fresh = re.match(r"([A-Z][\w&.-]*(?: [A-Z][\w&.-]*){0,3}?) (?:today |has today )"
                             r"(.+)", sentence.strip(), re.I)
            if fresh and title.casefold().startswith(fresh[1].casefold()+' '):
                action = _NEW_ACTION.match(fresh[2]) or _ANNOUNCED_ACTION.match(fresh[2])
                if action and _action_family(action['object']) in families:
                    return False
    return True


_PERFORMANCE_SCENARIO = re.compile(
    r"(?:what if (?:you|an investor) (?:had )?(?:bought|invested)|"
    r"if (?:you|an investor) (?:had )?(?:bought|invested)|how much would .{1,70} be worth)"
    r"[^;!?]{2,150}?\b((?:19|20)\d\d)\b[^;!?]{0,90}\??", re.I)
_DATED_RESULT = re.compile(
    rf"(?P<issuer>{_PROPER_DEBTOR})(?: \([A-Z.-]{{1,10}}\))? "
    r"(?P<verb>(?i:reports?|reported|announces?|announced|releases?|released|posts?|posted)) "
    r"(?P<metric>(?i:(?:(?:Q[1-4]|(?:first|second|third|fourth)[ -]quarter|annual) (?:20\d\d )?)?"
    r"(?:financial results|results|earnings|profits?)))"
    rf"(?: (?i:on) (?P<when>(?i:{_DATE})))?\.?")
_RETURN = re.compile(
    rf"(?P<issuer>{_PROPER_DEBTOR})(?: \([A-Z.-]{{1,10}}\))? "
    r"(?i:(?:shares?|stock) (?:rose|fell|jumped|gained|lost|rallied) (?:by )?"
    r"(?:\$\d+(?:\.\d+)?|\d+(?:\.\d+)?%) (?:on|after) "
    r"(?:the )?(?:CEO|chief executive)(?:['’]s)? return)"
    rf"(?: (?i:on) (?P<when>(?i:{_DATE})))?\.?")


def historical_action(row, title, excerpts):
    """Keep the date bound to the actor and action, never a quarter end or dateline."""
    try:
        published = date.fromisoformat(str(row.get('published_at'))[:10])
    except ValueError:
        return False
    bodies = {' '.join(x.split()) for x in excerpts if x and x.strip() != title.strip()}
    scenario = _PERFORMANCE_SCENARIO.fullmatch(title)
    if scenario and not bodies:
        return int(scenario[1]) < published.year and not re.search(
            r'\b(?:announces?|reports?|declares?|acquires?|issues?|approves?)\b', title, re.I)
    for pattern in (_DATED_RESULT, _RETURN):
        claim = pattern.fullmatch(title)
        if not claim:
            continue
        dates = [claim['when']] if claim['when'] else []
        for body in bodies:
            detail = pattern.fullmatch(body)
            if not detail or detail['issuer'].casefold() != claim['issuer'].casefold():
                return False
            if pattern is _DATED_RESULT and claim['metric'].casefold() != detail['metric'].casefold():
                return False
            if pattern is _RETURN and title.split(' on ')[0] != body.split(' on ')[0]:
                return False
            if detail['when']:
                dates.append(detail['when'])
        return bool(dates) and all((at := _date(value, published)) is not None
                                   and (published-at).days >= 2 for value in dates)
    return False


def secondary_recap_reason(row, title, excerpt, *, retained_excerpt=''):
    """Hold low-evidence recap formats only, not fresh issuer announcements."""
    if row.get('provider') not in _YAHOO:
        return None
    debtor, match = _supplier_bankruptcy(title)
    if debtor == '':
        return 'public_news_indirect_bankruptcy_subject'
    if debtor is None:
        match = _NAMED_FILING.fullmatch(title)
        debtor = match['debtor'] if match else None
    if debtor and _dated_filing_is_old(debtor, excerpt, row.get('published_at'),
                                       match['when'] if match else None):
        return 'public_news_historical_bankruptcy_filing'
    if historical_action(row, title, (excerpt, retained_excerpt)):
        return 'public_news_dated_retrospective'
    if _valuation_context(title, (excerpt, retained_excerpt)):
        return 'public_news_valuation_without_new_action'
    if _deal_recap(row, title, (excerpt, retained_excerpt)):
        return 'public_news_deal_recap_without_new_close'
    if _dividend_recap(row, title, (excerpt, retained_excerpt)):
        return 'public_news_dividend_recap_without_new_declaration'
    guidance = guidance_claim(title)
    if guidance and not _guidance_evidence(guidance, row, (excerpt, retained_excerpt)):
        return 'public_news_guidance_recap_without_new_release'
    if clinical_trial_recap(title) and not _verified_wire(row):
        return 'public_news_trial_recap_without_new_release'
    return None
