"""Short source-backed analyst notices; no inference, scoring or routing."""
from decimal import Decimal
import re

from news_analyst_routing import CONTROLS, RATING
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
    # Firm-specific ordering only; still require the explicit action.
    if (re.match(r'^Raymond James (?:upgrad|downgrad)(?:es?|ed)\b', title, re.I)
            and set(pair.values()) == {'strongbuy', 'outperform'}):
        return (pair['from'] == 'strongbuy') == (rating == 'down')
    for scale in _GRADE_SCALES:
        if pair['from'] in scale and pair['to'] in scale:
            delta = scale[pair['to']] - scale[pair['from']]
            return delta > 0 if rating == 'up' else delta < 0
    return False


# Multi-symbol feed metadata often contains the broker. Name the rated
# company verbatim and describe only the action, never either ticker's return.
_NAME = r"[A-Z][A-Za-z0-9.-]*(?: (?:[A-Z][A-Za-z0-9.-]*|of)){0,5}"
_NAMED = re.compile(
    rf"(?P<broker>{_NAME}) (?:"
    rf"(?:Adjusts|Raises|Lowers|Cuts) (?:Price Target on (?P<on>{_NAME})|(?P<pre>{_NAME}) Price Target)"
    rf" (?:to|from) [$€£]{_NUMBER}(?: (?:From|To|from|to) [$€£]{_NUMBER}| on [A-Za-z -]{{2,50}})?|"
    rf"Initiates (?P<initial>{_NAME}) at (?i:{RATING}) With [$€£]{_NUMBER} Price Target|"
    rf"(?:Upgrades|Downgrades) (?P<rated>{_NAME}) to (?i:{RATING}) From (?i:{RATING})"
    rf"(?:, Price Target is [$€£]{_NUMBER})?|"
    rf"(?i:cuts|raises|lowers) (?P<percent>{_NAME}) (?i:price target) "
    rf"(?P<pct>[1-9]\d?(?:\.\d+)?)%(?i: ahead of earnings)?)")


# Only full templates can safely replace model copy.
_ISSUER_NAME = rf"(?:{_NAME}|[a-z][A-Z][A-Za-z0-9.-]*)"
_SOURCE_TARGET = re.compile(
    rf'(?P<broker>{_NAME}) (?P<verb>Adjusts|Raises|Cuts?|Lowers) '
    rf'(?:Price Target on (?P<on>{_ISSUER_NAME})|(?:Its )?(?P<pre>{_ISSUER_NAME}) (?:Price )?Target) '
    rf'(?i:to) (?P<unit>(?:US|C|A)?[$€£])(?P<new>{_NUMBER}) (?i:from) (?P=unit)(?P<old>{_NUMBER})'
    rf'(?:, (?:Maintains|Keeps) (?P<rating>(?i:{RATING})) Rating)?'
    rf'(?:\. It Still Sees (?P<upside>\d+(?:\.\d+)?)% Upside)?\.?')


def source_target(title):
    if len(title) > 240 or re.search(r'\b(?:and|or|may|might|not|could|would|if|rumor|should|will|never|denies|reportedly)\b', title, re.I):
        return None
    match = _SOURCE_TARGET.fullmatch(title)
    if not match or ('Price Target' not in title and not match['upside']):
        return None
    subject = match['on'] or match['pre']
    if (subject.casefold() == match['broker'].casefold()
            or re.search(r'\b(?:revenue|sales|production|spending|budget|profit|growth|earnings|output)\b', subject, re.I)):
        return None
    return match


_RATED_STOCK = re.compile(
    rf'(?P<firm>{_NAME}) (?P<action>Upgrades|Downgrades) (?P<issuer>{_NAME}) Stock to '
    rf'(?P<grade>{RATING})(?: on (?:a |an )?[$€£][\d,.]+ (?:Billion|Million) [\w -]{{1,45}} Forecast)?', re.I)


def rated_stock(title):
    if len(title) > 220 or re.search(r'\b(?:if|may|not|could|denies|reportedly|and|or|might|would)\b', title, re.I):
        return None
    return _RATED_STOCK.fullmatch(title)


def analyst_headline(original, translated):
    rated = rated_stock(original or '')
    if rated and translated and rated['firm'].casefold() not in translated.casefold():
        return f"{rated['firm']} · {translated}"
    match = source_target(original or '')
    if not match:
        return clear_target_comparison(translated)
    key = analyst_change(original, None)
    if key not in ('target_up', 'target_down'):
        return clear_target_comparison(translated)
    subject = match['on'] or match['pre']
    verb = 'העלה' if key == 'target_up' else 'הוריד'
    unit = match['unit']
    text = (f"{match['broker']} {verb} את מחיר היעד של {subject} "
            f"מ־{unit}{match['old']} ל־{unit}{match['new']}")
    if match['rating']:
        text += f". הדירוג נותר {match['rating']}"
    if match['upside']:
        text += f". לפי בית ההשקעות עדיין יש פוטנציאל עלייה של {match['upside']}%"
    return text


def supported_symbols(original, tickers, company_name):
    """Related ticker metadata alone cannot select a specific security."""
    from news_pipeline import ALPHABET_PREFERRED_TICKERS

    rated = rated_stock(original)

    def supported(symbol):
        if rated:
            from news_pipeline import _headline_verifies_ticker
            if not _headline_verifies_ticker(symbol, company_name(symbol) or '', rated['issuer']):
                return False
        if re.search(rf'(?<!\w){re.escape(symbol)}(?!\w)', original):
            return True
        company = company_name(symbol) or ''
        if symbol in ALPHABET_PREFERRED_TICKERS or re.search(r'\b(?:preferred|preference|pfd)\b', company, re.I):
            return False
        if re.search(r'\b(?:ADR|ADS|depositary)\b', company, re.I):
            return bool(re.search(r'\b(?:ADR|ADS|depositary)\b', original, re.I))
        return True

    return [ticker for ticker in tickers if supported(ticker)]


def named_analyst_change(title):
    if len(title) > 240 or re.search(
            r'\b(?:and|or|but|not|may|could|might|expects?|rumou?r|plans?|reportedly|seeks?|'
            r'pending|despite|denies|unless|while|without|considers?|if)\b', title, re.I):
        return None
    if rated := rated_stock(title):
        direction = analyst_change(title, None)
        if direction in ('rating_up', 'rating_down'):
            return direction, rated['issuer']
    precise = source_target(title)
    if precise:
        direction = analyst_change(title, None)
        if direction in ('target_up', 'target_down'):
            return direction, precise['on'] or precise['pre']
    match = _NAMED.fullmatch(title)
    if not match:
        return None
    subject = match['on'] or match['pre'] or match['initial'] or match['rated'] or match['percent']
    if (subject.casefold() == match['broker'].casefold() or len(subject) > 90
            or re.search(r'\b(?:analysts?|price target|targets?|rating|upgrades?|downgrades?|'
                         r'cuts?|raises?|lowers?|reduces?|trims?|adjusts?|lifts?|boosts?)\b', subject, re.I)
            or re.search(r'\bon\b.*\b(?:cuts?|raises?|lowers?|upgrades?|downgrades?)\b', title, re.I)):
        return None
    direction = analyst_change(title, None)
    if direction and direction != 'unclear':
        return direction, subject
    return None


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
    if ticker and len(actor) == 2 and re.search(rf'(?<!\w){re.escape(ticker)}(?!\w)', actor[0], re.I):
        return 'unclear'  # The ticker may identify the broker.
    if ticker and (group := re.fullmatch(
            rf'(?P<symbol>[A-Z][A-Z0-9.-]{{0,9}}) Stock (?:Surges|Falls|Rises|Drops)[^:;!?]{{0,55}}: '
            rf'Why These (?:Two|Three|Four|Five|\d+) Analysts Have (?P<move>Hiked|Raised|Cut|Lowered) '
            rf'Price Targets On {_NAME}', title)):
        if group['symbol'] == ticker and not re.search(r'\b(?:and|or|not|but|except)\b', title, re.I):
            return 'target_up' if group['move'] in ('Hiked','Raised') else 'target_down'
    ratings = re.findall(rf'\b(upgrad(?:es?|ed)|downgrad(?:es?|ed))\b.{{1,110}}?\bto\s+{RATING}\b', title, re.I)
    if re.search(r'\b(?:upgrades?|downgrades?|upgraded|downgraded)\b', title, re.I) and not ratings:
        return 'unclear'
    from news_analyst_routing import short_equity_action
    if direction := short_equity_action(title):
        return 'target_' + direction
    targets = list(_TARGET.finditer(title))
    if not targets and source_target(title):
        targets = [re.search(r'\bTarget\b(?= to )', title, re.I)]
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
