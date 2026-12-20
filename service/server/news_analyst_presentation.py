"""Short source-backed analyst notices; no inference, scoring or routing."""
from decimal import Decimal
import re

from news_analyst_routing import CONTROLS
from news_copy import complementary_text

_AMOUNT = r'\d[\d,]*(?:\.\d+)?'
_CURRENCY = r'דולר(?:ים)?|אירו|ליש[״"]ט|שקלים'
_TARGET_COMPARISON = re.compile(
    rf'(?:ל[-־]\s*)?(?P<new>{_AMOUNT})\s+(?P<unit>{_CURRENCY})\s+מתוך\s+'
    rf'(?P<old>{_AMOUNT})\s+(?P=unit)(?=\W|$)')


def clear_target_comparison(text):
    if not re.search(r'מחיר(?:י)?\s+ה?יעד|יעד\s+(?:המחיר|מחיר)', text):
        return text

    def compare(match):
        old, new = (Decimal(match[name].replace(',', '')) for name in ('old','new'))
        direction = 'עלייה' if new > old else 'ירידה' if new < old else 'ללא שינוי'
        return f'מ־{match["old"]} ל־{match["new"]} {match["unit"]} ({direction})'

    return _TARGET_COMPARISON.sub(compare, text)


def compact_parts(title, summary, tickers=''):
    """Keep the headline and complementary translated facts verbatim.

    Omit repeated headline text, never guess which free-form summary clauses
    contain a firm, rating, target or caveat. Boilerplate and interpretation are
    removed by callers at their known template boundaries. License credits and
    publication times are appended separately by the existing caller.
    """
    title = CONTROLS.sub('', str(title or '')).strip()
    summary = CONTROLS.sub('', str(summary or '')).strip()
    if not title:
        title, summary = summary, ''
    parts = ['📊 '+clear_target_comparison(title)]
    if tickers:
        parts.append('מניות: '+tickers)
    summary = complementary_text(title, summary)
    if summary:
        parts.append(clear_target_comparison(summary))
    return parts

# Source changes only. A kept Buy rating does not cancel a target cut.
_NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
_PAIR = re.compile(
    rf'\b(to|from)\s*((?:US|C|A)?[$€£])\s*({_NUMBER})\s+'
    rf'(from|to)\s*((?:US|C|A)?[$€£])\s*({_NUMBER})(?![\w%]|[.,]\d)', re.I)
_ACTION = re.compile(
    r'\b(raises?|raised|lifts?|lifted|boosts?|hikes?|cuts?|lowers?|lowered|'
    r'trims?|trimmed|reduces?|reduced|adjusts?|adjusted)\b', re.I)
_TARGET = re.compile(r'\b(?:price[ -]target|target[ -]price|PT)\b', re.I)


# Compare grades only within the same vocabulary. A change of scale
# alone does not establish the direction of a recommendation.
_GRADE_SCALES = (
    {'strongsell': -2, 'sell': -1, 'hold': 0, 'neutral': 0, 'buy': 1, 'strongbuy': 2},
    {'neutral': 0, 'underweight': -1, 'equalweight': 0, 'overweight': 1},
    {'neutral': 0, 'underperform': -1, 'sectorunderperform': -1, 'marketperform': 0,
     'sectorperform': 0, 'outperform': 1, 'sectoroutperform': 1},
)


def _consistent_grades(title, rating, pattern):
    grades = re.findall(rf'\b(to|from)\s+({pattern})\b', title, re.I)
    if len(grades) < 2:
        return True
    pair = {key.lower(): re.sub(r'[ -]', '', value.lower()) for key, value in grades}
    if len(grades) != 2 or len(pair) != 2:
        return False
    for scale in _GRADE_SCALES:
        if pair['from'] in scale and pair['to'] in scale:
            delta = scale[pair['to']] - scale[pair['from']]
            return delta > 0 if rating == 'up' else delta < 0
    return False


def analyst_change(title, ticker):
    """Return a display key only for an explicit equity research event."""
    from news_analyst_routing import RATING, is_analyst_update

    if not is_analyst_update(title):
        return None
    if re.search(r'\b(?:not|denies|rumou?r|could|would|may|might|if|possible|pending)\b|[?;]', title, re.I):
        return 'unclear'
    symbols = set(re.findall(r'(?:\$|\()([A-Z][A-Z0-9.-]{0,9})\b', title.upper()))
    if symbols - {ticker} or re.search(r'\b(?:software|credit|bond|system|network) (?:rating|upgrade|downgrade)', title, re.I):
        return 'unclear'
    actor = re.split(r'\b(?:raises?|cuts?|downgrades?|upgrades?|adjusts?|initiates?|trims?|lowers?)\b',
                     title, maxsplit=1, flags=re.I)
    if len(actor) == 2 and re.search(rf'(?<!\w){re.escape(ticker)}(?!\w)', actor[0], re.I):
        return 'unclear'  # The ticker may identify the broker.
    ratings = re.findall(rf'\b(upgrad(?:es?|ed)|downgrad(?:es?|ed))\b.{{1,110}}?\bto\s+{RATING}\b', title, re.I)
    if re.search(r'\b(?:upgrades?|downgrades?|upgraded|downgraded)\b', title, re.I) and not ratings:
        return 'unclear'
    targets = list(_TARGET.finditer(title))
    if len(ratings) > 1 or len(targets) > 1:
        return 'unclear'
    rating = ('up' if ratings[0].lower().startswith('up') else 'down') if ratings else None
    if rating and not _consistent_grades(title, rating, RATING):
        return 'unclear'
    target = None
    if targets:
        match = targets[0]
        tail = title[match.end():]
        pairs = list(_PAIR.finditer(tail))
        actions = _ACTION.findall(title[:match.start()] + ' ' + re.split(r'\b(?:to|from)\b', tail, 1, flags=re.I)[0])
        if len(actions) > 1 or len(pairs) > 1:
            return 'unclear'
        if actions and re.search(r'\b(?:stock rating|equity rating|rating to|rating from|dividend|guidance|forecast)\b', title[:match.start()], re.I):
            return 'unclear'
        if actions:
            word = actions[0].lower()
            if not word.startswith('adjust'):
                target = 'up' if word.startswith(('rais','lift','boost','hik')) else 'down'
        if pairs:
            first, unit, a, second, other, b = pairs[0].groups()
            if first.lower() == second.lower() or unit.lower() != other.lower():
                return 'unclear'
            new, old = (Decimal(v.replace(',', '')) for v in (a,b))
            if first.lower() == 'from':
                new, old = old, new
            if min(old, new) <= 0:
                return 'unclear'
            movement = 'up' if new > old else 'down' if new < old else 'flat'
            if target and movement != target:
                return 'unclear'
            target = movement
        elif re.search(r'\bfrom\b', tail, re.I) and re.search(r'[$€£]', tail):
            return 'unclear'
    if rating and target in ('up','down'):
        return 'analyst_mixed' if rating != target else 'both_' + rating
    if rating:
        return 'rating_' + rating
    if target:
        return 'target_' + target
    initial = re.search(rf'\binitiat(?:es?|ed)\b.{{1,110}}?\b(?:at|with)\s+(?:an? )?({RATING})\b', title, re.I)
    if initial:
        grade = initial[1].lower()
        if grade.endswith(('buy','overweight','outperform')):
            return 'initial_up'
        if grade.endswith(('sell','underweight','underperform')):
            return 'initial_down'
        if grade in ('neutral','hold','equalweight','equal weight','market perform'):
            return 'initial_flat'
    return 'unclear'
