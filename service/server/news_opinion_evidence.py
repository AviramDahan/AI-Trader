"""Separate a named change of view from an undated performance statistic."""
import re

from news_analyst_routing import CONTROLS

_NAME = r"[A-Z][\w'’-]*(?: [A-Z][\w'’-]*){0,3}"
_VIEW = re.compile(
    rf"(?P<who>{_NAME}) (?:(?i:flips? to|turns? into) (?:a )?(?P<object>{_NAME}) "
    rf"(?P<side>(?i:bull|bear))|(?i:turns?|turned|goes|went) (?P<stance>(?i:bullish|bearish)) "
    rf"(?i:on|about) (?P<subject>{_NAME}))"
    rf"(?:[.;:—] +(?P<rival>{_NAME}) (?i:has a problem|faces a challenge))?"
    r"(?:[.:;—]| [-–]) +(?P<stat>.+)"
)
_CHANGE = re.compile(
    r"\b(?:fares?|ticket prices?|ride prices?|trip costs?|bookings|deliveries|sales|shipments|ridership) "
    r"(?:fell|dropped|slid|rose|grew|jumped|climbed|declined|surged) (?:by )?\d+(?:\.\d+)?%"
    r"(?: (?:in|over) (?:a|one|1) (?:day|week|month|year)| overnight)?[.!]?$", re.I)
_FARE = re.compile(
    r"\b(?:fares (?:fell|rose|jumped|dropped|slid|climbed|surged|declined|down|up)|"
    r"(?:ride|taxi|airline|bus|train|trip) fares?|fare (?:quotes?|rates?|prices?|fell|rose|cuts?|hikes?))\b", re.I)
_RIDE = re.compile(r"(?:תערי[ףפ](?:י|ים)?|מחיר(?:י|ים)?|עלות) (?:ה?נסיע(?:ה|ות)|הרכבת|הטיס(?:ה|ות))")


def opinion_title(source):
    """Only use self-contained clauses. Duration is not a measurement date.

    Never bind a figure to article publication, another clause or a ticker.
    Explicitly dated or attributed data outside this shape stays in translation.
    """
    title = ' '.join(CONTROLS.sub('', source or '').split())
    if '%' not in title or not (m := _VIEW.fullmatch(title)):
        return None
    stat = m['stat']
    change = _CHANGE.search(stat)
    if not change or not re.fullmatch(r"[\w'’ -]{0,75}", stat[:change.start()]):
        return None
    if re.search(r'\b(?:today|yesterday|according|reports?|says?|as of|on|since|in|during|Q[1-4]|\d+)\b',
                 stat[:change.start()], re.I):
        return None
    positive = (m['side'] or m['stance']).lower().startswith('bull')
    view = 'חיובית' if positive else 'שלילית'
    result = f"{m['who']} עבר לעמדה {view} לגבי {m['object'] or m['subject']}"
    if m['rival']:
        result += f". לפי הכתבה, הדבר מציב אתגר בפני {m['rival']}"
    return result


_VEHICLE = re.compile(r"מחיר(?:י|ים)? (?:ה?רכב|ה?מכוני[תו]|ה?רכישה)")
_FARE_MOVE = re.compile(
    r"\bfares? (?P<move>fell|dropped|slid|declined|rose|jumped|climbed|surged) "
    r"(?:by )?(?P<size>\d+(?:\.\d+)?)%", re.I)


def _shows_metric(source, shown):
    if _RIDE.search(shown) or _VEHICLE.search(shown):
        return True
    # Rendering can lose the noun itself. Link only figures present in the fare evidence.
    return any(re.search(rf'(?<![\d.]){re.escape(value)}(?![\d.])', shown)
               for value in re.findall(r'\d+(?:\.\d+)?%|(?<=\$)\d+(?:\.\d+)?', source))


def _fare_context(source, shown):
    """Check explicit evidence on the fare claim, never the feed timestamp."""
    from news_macro_release_groups import MONTHS

    if not _RIDE.search(shown) or _VEHICLE.search(shown):
        return False
    move = _FARE_MOVE.search(source)
    if move and '%' in shown:
        down = move['move'].lower() in {'fell', 'dropped', 'slid', 'declined'}
        opposite = r'עלו|עלה|עלתה|זינק\w*|התייקר\w*|עלייה' if down else r'ירד\w*|נפל\w*|הוזל\w*|ירידה'
        if (not re.search(rf'(?<![\d.]){re.escape(move["size"])}\s*%', shown)
                or re.search(rf'\b(?:{opposite})\b', shown)):
            return False
    if re.search(r'\btracker\b', source, re.I) and not re.search(r'מעקב|ניטור|Tracker', shown, re.I):
        return False
    unit = re.search(r'\$(\d+(?:\.\d+)?)\s*(?:/|per )\s*(mile|mi|km|kilometer)\b', source, re.I)
    if unit:
        distance = 'מייל' if unit[2].lower().startswith('mi') else 'ק["״]?מ|קילומטר'
        if not re.search(rf'(?<![\d.]){re.escape(unit[1])}\s*(?:דולר|\$)?\s*(?:ל|/)(?:{distance})\b', shown):
            return False
    stamp = re.search(r'\bon ([A-Za-z]{3,9})\.? (\d{1,2})\b(?:,? (20\d\d))?', source, re.I)
    if stamp and (month := MONTHS.get(stamp[1][:3].lower())):
        year = rf'\s+{stamp[3]}' if stamp[3] else ''
        if not re.search(rf'(?<!\d)0?{int(stamp[2])}\s+ב?{month}{year}\b', shown):
            return False
    return True


def fare_feedback(title, shown, excerpt=''):
    if compact := opinion_title(title):
        if not shown.rstrip().endswith(compact) or '%' in shown:
            return 'Keep only the attributed view. Do not present an undated statistic as a new event.'
    elif _FARE.search(title) and not _fare_context(title, shown):
        return 'Keep trip fares, measurement date, tracker attribution and the original per-distance unit.'
    elif _FARE.search(excerpt) and _shows_metric(excerpt, shown) and not _fare_context(excerpt, shown):
        return 'Translate fares as תעריפי נסיעה, not vehicle prices. Preserve the measurement date, source and unit.'
    return None
