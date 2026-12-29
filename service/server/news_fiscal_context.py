"""Separate measured operating performance from the outlook in financial recaps."""
import re
from dataclasses import dataclass

from news_analyst_routing import CONTROLS

_CHANGE = re.compile(
    r'\b(?P<metric>sales|revenues?|earnings(?: per share)?|EPS|profits?|(?:net|operating) income|bookings)'
    r' (?:had |have |has )?(?P<verb>jumped|surged|rose|climbed|advanced|grew|increased|soared|'
    r'fell|declined|decreased|slid|dropped|plunged|tumbled) (?:by )?(?P<value>\d+(?:\.\d+)?)%', re.I)
_CONTRAST = re.compile(r'\b(?:but|while|yet|though|however|even as|as|despite)\b|[;—]', re.I)
_OUTLOOK = re.compile(r'\b(?:guidance|outlook|forecast|(?:management|company|it) (?:sees|expects))\b', re.I)
_RELEASE = re.compile(
    r'\b(?:reports|announces|releases|issues|raises|cuts|lowers|reaffirms|'
    r'today (?:reported|announced|released|issued)|(?:reported|announced|released|issued) today)\b', re.I)
_PERIOD = re.compile(
    r'\b(?:Q([1-4])|([1-4])Q|(first|second|third|fourth)[ -]quarter)(?:[ ,/-]*(?:FY ?)?(20\d{2}))?\b'
    r'|\b(?:FY|fiscal year) ?(20\d{2})\b', re.I)
_YEARLY = re.compile(r'\b(?:YoY|y/y|year[ -]over[ -]year|from a year earlier|versus last year)\b', re.I)
_SEQUENTIAL = re.compile(r'\b(?:QoQ|q/q|quarter[ -]over[ -]quarter|sequentially)\b', re.I)
_ORDINALS = ('first', 'second', 'third', 'fourth')
_HE = ('ראשון', 'שני', 'שלישי', 'רביעי')


def _period(text):
    if not (m := _PERIOD.search(text)):
        return None
    quarter = m[1] or m[2] or (_ORDINALS.index(m[3].lower()) + 1 if m[3] else 0)
    return int(quarter), m[4] or m[5]


def _split(text):
    change = _CHANGE.search(text)
    if not change:
        return None
    boundary = _CONTRAST.search(text, change.end())
    if not boundary or not _OUTLOOK.search(text, boundary.end()):
        return None
    return change, text[:boundary.start()], text[boundary.end():]


@dataclass(frozen=True)
class Context:
    actual: str
    outlook: str
    value: str


def fiscal_context(title, excerpt=''):
    """An unrelated body date, publisher timestamp or forecast year cannot date results."""
    title = ' '.join(title.split())
    pair = _split(title)
    if not pair:
        return None
    change, actual, outlook = pair
    if not _period(actual) and (_RELEASE.search(actual) or _RELEASE.search(outlook)):
        return None
    if excerpt and excerpt.strip() != title:
        # Only a matching issuer + metric + change in the same claim adds context.
        lead = re.split(r'(?<=[.!?])\s+', ' '.join(excerpt.split()), 1)[0]
        if other := _CHANGE.search(lead):
            # The period must belong to this subject, not e.g. a peer's Q3 results.
            def subject(line, event):
                prefix = _PERIOD.sub('', line[:event.start()]).strip(' ,:')
                prefix = re.sub(r'^(?:in|for|during)\s*,?\s+', '', prefix, flags=re.I)
                return re.sub(r' (?:today )?(?:reports?|reported|announces?|announced)(?: today)?'
                              r'(?: that)?(?: its)?$', '', prefix.rstrip(), flags=re.I).casefold()

            issuer = subject(actual, change)
            if issuer and issuer == subject(lead, other) and other[0].casefold() == change[0].casefold():
                boundary = _CONTRAST.search(lead, other.end())
                prior = lead[:boundary.start()] if boundary else lead
                if _period(actual) and _period(prior) and _period(actual) != _period(prior):
                    return Context('', '', change['value'])
                actual += ' ' + prior
                if boundary and _OUTLOOK.search(lead, boundary.end()):
                    outlook += ' ' + lead[boundary.end():]
    return Context(actual, outlook, change['value'])


def unanchored_result(title, excerpt='', retained=''):
    context = fiscal_context(title, excerpt or retained)
    if not context:
        return False
    if not _period(context.actual):
        return True
    if retained and excerpt and retained != excerpt:
        other = fiscal_context(title, retained)
        if not other or _period(other.actual) != _period(context.actual):
            return True
    return False


def _shown(period, text):
    if not period:
        return True
    quarter, year = period
    return ((not year or re.search(rf'(?<!\d){year}(?!\d)', text))
            and (not quarter or re.search(rf'רבעון\s+(?:ה?{_HE[quarter-1]}|{quarter})|Q{quarter}\b', text, re.I)))


def fiscal_feedback(title, excerpt, text):
    context = fiscal_context(title, excerpt)
    if not context:
        return None
    text = CONTROLS.sub('', text)
    # Bind an outlook horizon to its own clause, never count it as the actual period.
    parts = re.split(r'\s+(?:אך|אבל|אולם|בעוד|ואילו|מנגד)\s+|[;—]|\.\s+', text, 1)
    if re.search(r'\b(?:היום|הבוקר|כעת|זה עתה)\b', text) and not re.search(
            r'\b(?:today|this morning|just now)\b', context.actual + ' ' + context.outlook, re.I):
        return 'Do not add recency to a past result or forecast from an article dateline.'
    actual = parts[0]
    outlook = parts[1] if len(parts) > 1 else ''
    if (not _period(context.actual) or not _shown(_period(context.actual), actual)
            or not re.search(r'תחזית|צופה|צופים|צפי|ציפיות|מעריכ', text)
            or not re.search(rf'(?<![\d.]){re.escape(context.value)}\s*%', actual)
            or not _shown(_period(context.outlook), outlook)):
        return 'Keep the measured change and its fiscal period separate from the forecast horizon. Never infer a period.'
    if _YEARLY.search(context.actual) and not re.search(r'מקביל|אשתקד|שנתי|לעומת השנה (?:שעברה|הקודמת)|YoY', actual, re.I):
        return 'Keep the year-over-year comparison with the reported change.'
    if (not _YEARLY.search(context.actual) and re.search(r'מקביל|אשתקד|YoY', actual, re.I)
            or not _SEQUENTIAL.search(context.actual) and re.search(r'רבעון (?:הקודם|שעבר)|QoQ', actual, re.I)):
        return 'Do not infer an annual or sequential comparison unless stated in the source.'
    if _SEQUENTIAL.search(context.actual) and not re.search(r'רבעון (?:הקודם|שעבר)|QoQ', actual, re.I):
        return 'Preserve the quarter-over-quarter basis.'
    if re.search(r'\b(?:total|company.wide|consolidated) revenues?\b', context.outlook, re.I) and not re.search(
            r'(?:כלל|סך|סך כל) (?:ה)?הכנסות|הכנסות (?:ה)?(?:כוללות|מאוחדות)', outlook):
        return 'Preserve company-wide revenue in the outlook, not segment sales.'
    return None
