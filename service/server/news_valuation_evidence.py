"""Bind a valuation opinion and a measured stock move to their respective evidence."""
import re

_PERIOD = r'(?:over|in|during) (?:the )?(?:past |last |trailing )?([1-9]\d? |one |a )?(days?|weeks?|months?|years?)'
_MOVE = r'(fell|slid|dropped|declined|rose|gained|climbed) (?:by )?(\d+(?:\.\d+)?)%'
_VIEW = re.compile(
    r"([A-Z][\w&.'’-]*(?: [A-Z][\w&.'’-]*){0,4}?)(?: \([A-Z][A-Z.-]{0,9}\))? "
    r'(?i:(?:stock |shares )?(?:still )?(?:looks?|appears?|seems?|trades?) (?:to be )?'
    r'(at a discount|below fair value|above fair value|undervalued|overvalued) (?:as|after) (?:its )?shares '
    + _MOVE + rf'(?: {_PERIOD})?\.?)')
_DURATIONS = {'day': ('יום', 'ימים'), 'week': ('שבוע', 'שבועות'),
              'month': ('חודש', 'חודשים'), 'year': ('שנה', 'שנים')}


def _duration(number, unit):
    if not unit:
        return ''
    n = (number or '1').strip().lower()
    singular, plural = _DURATIONS[unit.lower().rstrip('s')]
    if not number and unit.lower().endswith('s'):
        return plural
    return singular if n in ('1', 'a', 'one') else n + ' ' + plural


def valuation_copy(facts):
    title = ' '.join(facts['title'].split())
    match = _VIEW.fullmatch(title)
    if not match:
        return None
    issuer, view, action, amount, number, unit = match.groups()
    if re.search(r"\b(?:Not|May|Might|Could|If|Why|How|Or|And|Says|Analyst|Still|Stock|Shares)\b", issuer):
        return None
    period = _duration(number, unit)
    excerpt = ' '.join(facts['source_excerpt'].split())
    if excerpt and excerpt != title:
        # Never attach another stock's horizon or silently merge rounded values.
        body = re.fullmatch(re.escape(issuer) + r"(?:['’]s)? (?:shares|stock) " + _MOVE
                            + ' ' + _PERIOD + r'\.?', excerpt, re.I)
        if not body or body[1].lower() != action.lower() or body[2] != amount:
            return None
        measured = _duration(body[3], body[4])
        if period and period != measured:
            return None
        period = measured
    publisher = (facts.get('publisher') or '').strip().rstrip('.')
    byline = ('לפי הערכת ' + publisher if re.fullmatch(r"[A-Za-z][\w .&'’-]{1,55}", publisher)
              else 'לפי הערכת כותבי הכתבה')
    relation = 'מתחת לשווי ההוגן' if view.lower() in ('at a discount', 'below fair value', 'undervalued') else 'מעל לשווי ההוגן'
    move = 'עלתה' if action.lower() in ('rose', 'gained', 'climbed') else 'ירדה'
    interval = 'במשך ' + period if period else '(התקופה לא צוינה בכותרת)'
    return f'{byline}, מניית {issuer} נסחרת {relation}. המניה {move} ב־{amount}% {interval}'


def valuation_feedback(title, excerpt, text):
    """Richer bodies still take the model path, with an explicit attribution check."""
    match = _VIEW.fullmatch(' '.join(title.split()))
    if not match:
        return None
    if not re.search(r'לפי|לדעת|להערכת|בהערכת|מעריכ|על פי|סבור|לטענת', text):
        return 'Attribute the fair value estimate to the article or named author, not an established fact.'
    if not match[6] and excerpt.strip() in ('', title) and re.search(
            r'היום|אתמול|השנה|אשתקד|(?:ב|ה)(?:יום|שבוע|חודש|שנה) האחרון|(?:במשך|במהלך)\s+\d+', text):
        return 'Do not infer a stock return period from the publication date.'
    return None
