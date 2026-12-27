"""Narrow source-only checks for secondary recaps and indirect issuer headlines.

Article publication timestamps are not proof of a filing/announcement date.
Only bind dates adjacent to the same named debtor and filing predicate. Do not
infer a date from unrelated history, a future hearing, or model-generated text.
"""
import re
from datetime import date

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

# A recent article timestamp alone cannot date a past-tense outlook
# change framed around a trend. Keep this rule to unsupported headlines.
_GUIDANCE_ACTION = (
    r"\b(?:raised|lifted|increased|boosted|lowered|reduced|trimmed) "
    r"(?:its )?(?:(?:full[- ]year|annual|quarterly|FY ?\d{2,4}) )?"
    r"(?P<metric>revenue|sales|earnings|EPS|profit) (?:guidance|outlook|forecast)\b")
_GUIDANCE_RECAP = re.compile(
    _GUIDANCE_ACTION + rf"(?P<post> (?:today|on {_DATE}))? (?:as|amid|after|on the back of) .+", re.I)
_GUIDANCE_PREFIX = re.compile(
    rf'^(?:on (?P<when>{_DATE})|(?P<today>today))[,]? [\w&.()’ -]{{1,90}} $', re.I)
_GUIDANCE_BEFORE = re.compile(rf'\bon (?P<when>{_DATE}),? $', re.I)
_CURRENT_RELEASE = re.compile(r'\b(?:today|just|now|this morning|this afternoon|has|have),? $', re.I)


def guidance_recap(title):
    """Candidate for bounded wire recovery, independent of provider claims."""
    return _GUIDANCE_RECAP.search(' '.join(title.split()))


def _guidance_evidence(match, published_at, excerpt):
    # Explicit event dates outrank relative language and syndication time.
    lead = match.string[:match.start()]
    prefix = _GUIDANCE_PREFIX.fullmatch(lead)
    before = _GUIDANCE_BEFORE.search(lead)
    post = (match['post'] or '').strip().lower()
    dates = [m['when'] for m in (prefix, before) if m and m['when']]
    if post.startswith('on '):
        dates.append(post[3:])
    if dates:
        try:
            published = date.fromisoformat(str(published_at)[:10])
        except ValueError:
            return False
        return all(_date(value, published) == published for value in dates)
    if (prefix and prefix['today']) or _CURRENT_RELEASE.search(lead) or post == 'today':
        return True
    # A short provider summary alone is not proof. Require the same issuer,
    # change and metric immediately linked to a current announcement.
    issuer = re.sub(r'\s*\([A-Z.\-]{1,12}\)$', '', lead.strip())
    if issuer and excerpt:
        action = match.string[match.start():match.end('metric')]
        names = {issuer}
        short = issuer.split()[0]
        if len(short) >= 4:
            names.add(short)
        for name in names:
            if re.search(rf"^\s*{re.escape(name)} today {re.escape(action)} "
                         r"(?:guidance|outlook|forecast)\b", excerpt, re.I):
                return True
    return None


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


def secondary_recap_reason(row, title, excerpt):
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
    guidance = guidance_recap(title)
    if guidance:
        evidence = _guidance_evidence(guidance, row.get('published_at'), excerpt)
        if evidence is False:
            return 'public_news_guidance_recap_without_new_release'
        if evidence is True:
            return None
    if guidance or clinical_trial_recap(title):
        # A verified issuer wire is a separate source lane.
        from urllib.parse import urlsplit
        from news_events.yahoo_press_release import HOST, SOURCE_KIND, WIRES
        from news_source_links import safe_source_url
        issuer_wire = (row.get('source_kind') == SOURCE_KIND
                       and str(row.get('original_publisher') or row.get('publisher') or '').strip().casefold() in WIRES
                       and urlsplit(safe_source_url(row.get('url') or '')).hostname == HOST)
        if guidance and not issuer_wire:
            return 'public_news_guidance_recap_without_new_release'
        if not issuer_wire:
            return 'public_news_trial_recap_without_new_release'
    return None
