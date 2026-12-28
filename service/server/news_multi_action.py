"""Translate paired, title-only equity actions without transferring facts between issuers."""
import re

from news_analyst_routing import CONTROLS, is_analyst_update

_NAME = r"[A-Z][A-Za-z&.'-]*(?: (?:[A-Z][A-Za-z&.'-]*|of)){0,5}"
_TARGET = r"(?i:price[ -]target|target[ -]price)"
_PASSIVE = re.compile(
    rf"(?P<issuer>{_NAME}) (?:(?i:stock |rating )?(?P<rating>(?i:upgraded|downgraded))|"
    rf"{_TARGET} (?P<target>(?i:raised|lifted|increased|cut|lowered|reduced)))")
_ACTIVE = re.compile(
    rf"(?:(?P<rating>(?i:upgrades|downgrades)) (?P<rated>{_NAME})|"
    rf"(?P<target>(?i:raises|lifts|increases|cuts|lowers|reduces)) "
    rf"(?:{_TARGET} (?i:on|for) (?P<on>{_NAME})|(?P<pre>{_NAME}) {_TARGET}))")
_CONTEXT = re.compile(
    rf"(?P<firm>{_NAME}) (?P<verb>(?i:plays down|downplays|dismisses)) "
    r"(?P<topic>[A-Za-z -]{2,60}) (?i:fears|concerns|worries)")
_UNCERTAIN = re.compile(
    r"\b(?:not|never|could|would|may|might|will|if|no|denies|reportedly|rumou?rs?|"
    r"potential|possibly|likely|expected|plans?|unconfirmed|credit|bond|debt|software|"
    r"rating|shares?|stock|target|downgraded|upgraded|and|or|but|as|by|from|to)\b", re.I)


def _action(match):
    fields = match.groupdict()
    issuer = next(fields.get(k) for k in ('issuer', 'rated', 'on', 'pre') if fields.get(k))
    if _UNCERTAIN.search(issuer):
        return None
    kind = 'דירוג המניה' if match['rating'] else 'מחיר היעד'
    change = (match['rating'] or match['target']).lower()
    verb = 'הועלה' if change.startswith(('upgrad', 'rais', 'lift', 'increas')) else 'הורד'
    return issuer, kind, f'{kind} של {issuer} {verb}'


def _context(text):
    match = _CONTEXT.fullmatch(text)
    if not match or _UNCERTAIN.search(match['firm']):
        return None
    # Preserve the scope of the broker's opinion, not a new claim about the sector.
    topic = match['topic'].casefold().replace('-', ' ')
    subject = {
        'weight loss drug': 'מתרופות לירידה במשקל', 'weight loss drugs': 'מתרופות לירידה במשקל',
        'tariff': 'ממכסים', 'inflation': 'מאינפלציה', 'recession': 'ממיתון',
        'demand': 'בנוגע לביקוש', 'competition': 'מתחרות',
    }.get(topic)
    if not subject:
        return None
    verb = 'דוחה את' if match['verb'].casefold() == 'dismisses' else 'ממעיט בחשיבות'
    return f"{match['firm']} {verb} החששות {subject}"


def multi_action_title(title, excerpt=''):
    """Require two independent complete clauses. Richer stories retain the normal evidence path."""
    if not title or len(title) > 320:
        return None
    source = ' '.join(CONTROLS.sub('', title).split())
    if excerpt and ' '.join(excerpt.split()) not in ('', source):
        return None
    if not is_analyst_update(source):
        return None
    main, *context = re.split(r'\s+as\s+', source.removesuffix('.'), maxsplit=1, flags=re.I)
    parts = re.split(r'[,;]\s+(?:and )?| and ', main, flags=re.I)
    if len(parts) != 2:
        return None
    firm = ''
    if start := re.fullmatch(rf"({_NAME}) ((?i:upgrades|downgrades|raises|lifts|increases|cuts|lowers|reduces) .+)", parts[0]):
        firm, parts[0] = start.groups()
        if context or _UNCERTAIN.search(firm):
            return None
    pattern = _ACTIVE if firm else _PASSIVE
    actions = []
    for part in parts:
        if not (match := pattern.fullmatch(part)) or not (action := _action(match)):
            return None
        actions.append(action)
    first, second = actions
    if first[0].casefold() == second[0].casefold() or first[1] == second[1]:
        return None
    line = f'{first[2]} ואילו {second[2]}'
    if context:
        if not (note := _context(context[0])):
            return None
        return f'{line}. {note}'
    return f'{firm}: {line}' if firm else line
