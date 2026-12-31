"""Lossless headline context. Never treat the feed timestamp as an event date."""
import re
from news_valuation_evidence import _duration, _PERIOD, _MOVE

_ISSUER = r"[A-Z][\w’&.-]*(?: [A-Z][\w’&.-]*){0,4}?"
_SYMBOL = r"[A-Z][A-Z.-]{0,9}"
_RANK = re.compile(
    rf"({_ISSUER}) \(({_SYMBOL})\) (?i:(upgraded|downgraded) to "
    r"(strong buy|buy|hold|sell|strong sell)(?: on (?:the )?([\w -]{1,36} rank))?(?:: here['’]s why)?[.!]?)")
_MOVE_VIEW = re.compile(
    rf"({_ISSUER})(?: \({_SYMBOL}\))? (?i:(?:stock |shares )?{_MOVE}(?: {_PERIOD})?,? "
    r"(?:but|yet) (?:the|its) (business|fundamentals) (?:has |have )?changed (?:far |much )?less\.?)")
_PROFILE = re.compile(
    rf"({_ISSUER}) (?i:is an? )\$(\d+(?:\.\d+)?)\s*(?i:(b|bn|billion|m|million)[ -]a[ -]year business owned by )"
    r"(\d+(?:,\d{3})*) (?i:(farming families|farmers|families|members|employees|workers)\. "
    r"they (narrowly )?rejected )" + rf"({_ISSUER})['’]s (?i:offer|bid)(?: (?i:in) (\d{{4}}))?\.?")
_OWNERS = {'farming families': 'משפחות חקלאים', 'families': 'משפחות', 'farmers': 'חקלאים',
           'members': 'חברים', 'employees': 'עובדים', 'workers': 'עובדים'}


_CREDIT = re.compile(
    rf"({_ISSUER})(?:['’]s)? (?i:(annualized )?net charge[- ]off rate (?:was|at|is) )"
    r"(\d+(?:\.\d+)?)%(?:[,;] (?i:delinquency rate (?:was|is|at) )(\d+(?:\.\d+)?)%)?\.?")


def explicit_rank(title):
    match = _RANK.fullmatch(title)
    return bool(match and match[5])


def context_copy(facts):
    title = ' '.join(facts['title'].split())
    excerpt = ' '.join(facts['source_excerpt'].split())
    from news_claim_context import claim_copy
    if copy := claim_copy(title, excerpt):
        return copy
    publisher = (facts.get('publisher') or '').strip()
    if len(title) > 300 or not re.fullmatch(r"[A-Za-z][\w .&'’-]{1,55}", publisher):
        return None
    if re.match(r'(?i:why|if|did|how|when|could|may|not)\b', title):
        return None
    empty = excerpt in ('', title)
    if empty and (m := _CREDIT.fullmatch(title)):
        issuer = m[1].removesuffix("'s").removesuffix("’s")
        annual = ' במונחים שנתיים' if m[2] else ''
        late = f' · שיעור הפיגורים {m[4]}%' if m[4] else ''
        return f'{issuer} · שיעור מחיקות החוב נטו{annual} {m[3]}%{late}'
    if empty and (m := _RANK.fullmatch(title)):
        name, ticker, change, grade, rank = m.groups()
        verb = 'עלה' if change.lower() == 'upgraded' else 'ירד'
        evidence = f'לפי {rank}' if rank else 'זהות הגוף המדרג אינה מצוינת בכותרת'
        return f'לפי {publisher}, הדירוג של {name} ({ticker}) {verb} ל־{grade} · {evidence}'
    if m := _MOVE_VIEW.fullmatch(title):
        name, action, amount, number, unit, metric = m.groups()
        if re.search(r'\b(sales|revenue|income|profit|earnings|margin|deliveries|output|orders|dividend|EPS)\b', name, re.I):
            return None
        period = _duration(number, unit)
        if not empty:
            # Only use an explicit same-issuer, same-measurement period.
            body = re.fullmatch(re.escape(name) + r"(?:['’]s)? (?:stock|shares) " + _MOVE
                                + ' ' + _PERIOD + r'\.?', excerpt, re.I)
            if not body or body[1].lower() != action.lower() or body[2] != amount:
                return None
            measured = _duration(body[3], body[4])
            if period and period != measured:
                return None
            period = measured
        move = 'עלתה' if action.lower() in ('rose', 'gained', 'climbed') else 'ירדה'
        span = 'במשך ' + period if period else '(תקופת השינוי לא צוינה בכותרת)'
        basis = 'בפעילות העסקית' if metric.lower() == 'business' else 'בנתוני היסוד'
        return f'מניית {name} {move} ב־{amount}% {span}. להערכת {publisher}, השינוי {basis} היה קטן יותר'
    if empty and (m := _PROFILE.fullmatch(title)):
        name, amount, scale, count, owners, narrow, bidder, year = m.groups()
        unit = 'מיליארד' if scale.lower().startswith('b') else 'מיליון'
        owner = _OWNERS[owners.lower()]
        when = f'בשנת {year}' if year else 'במועד שלא צוין בכותרת'
        margin = ' ברוב דחוק' if narrow else ''
        return (f'לפי {publisher}, מחזור הפעילות השנתי של {name} הוא {amount} {unit} דולר. '
                f'הבעלים ({count} {owner}) דחו{margin} את ההצעה של {bidder} {when}')
    return None
