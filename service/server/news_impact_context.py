"""Validate optional local review against a complete, issuer-bound source event."""
import re

_NAME = r"(?P<issuer>[\w .&()-]{1,70}?)"
_COURT = r"(?P<authority>(?:(?:US|UK|Federal|State|Appeals) )?Court)"
_CASE = r"(?:[\w-]+ ){0,4}(?:lawsuit|case|claim|complaint)"
_DISMISS = re.compile(
    rf"{_COURT} (?P<verb>rejects|denies|grants) {_NAME}['’]s "
    rf"(?:motion|attempt|request|bid) to dismiss (?:a |the )?{_CASE}", re.I)
_AGAINST = re.compile(
    rf"{_COURT} (?:dismisses|throws out) (?:a |the )?{_CASE} against {_NAME}", re.I)
_FDA = re.compile(
    rf"(?P<authority>FDA) (?P<verb>clears|approves|rejects|revokes) {_NAME}['’]s "
    r"[\w-]+(?: [\w-]+){0,12}", re.I)
_MOVE = (r"(?: stocks?| shares?) (?:edges? (?:lower|higher)|slips?|rises?|falls?|jumps?|"
         r"surges?|drops?|climbs?)(?: \d+(?:\.\d+)?%)? (?:as|after|on)")
_FACT = (r"(?:(?:Q[1-4]|20\d\d|(?:first|second|third|fourth)[ -]quarter) )?"
         r"(?:adjusted )?(?:earnings|profit|revenue|sales|EPS|results)(?: outlook| forecast)?")
_RESULTS = re.compile(
    rf"{_NAME}(?:{_MOVE})? {_FACT} (?:(?P<beat>beats?|tops?|exceeds?)|"
    r"(?P<miss>miss(?:es)?|trails?|falls? short of)) (?:analyst |wall street )?"
    r"(?:estimates|expectations)(?: on (?:surging|strong|weak|slowing) [\w -]{1,45})?", re.I)
_SALES = re.compile(rf"{_NAME}{_MOVE} (?:Q[1-4] )?Results Clash With Sales Decline", re.I)
_TENSION = re.compile(
    rf"{_NAME} {_FACT} (?P<first>rises?|falls?|declines?|grows?) (?:but|while|yet|and) "
    rf"{_FACT} (?P<second>rises?|falls?|declines?|grows?)", re.I)
_LICENSE = re.compile(
    rf"{_NAME} (?P<verb>wins|secures|secured|receives|loses|lost|surrenders) "
    r"(?:a |the |its )?(?:new )?(?:manufacturing |operating |marketing )?(?:license|permit|patent)", re.I)
_UPDATE = re.compile(rf"{_NAME} (?:provides|issues|announces) (?:a |an )?(?:business|operational|corporate) update", re.I)
_UNSAFE = re.compile(
    r"\b(?:allegedly|may|might|could|would|reportedly|denies reports|rumou?r|pending|"
    r"possible|not|no|never|unless|if|rival|competitor|seeks|appeals against|"
    r"instructions?|ignore|prompt|instead|except|disputed|reversed|appealed|delayed|halted|paused|withdrawn|revoked|rescinded|refuses?)\b|[?!;:]", re.I)


def _event(text):
    if _UNSAFE.search(text):
        return None
    text = text.removesuffix('.')
    if m := _TENSION.fullmatch(text):
        def rising(verb):
            return verb.lower().startswith(('rise', 'grow'))
        if rising(m['first']) != rising(m['second']):
            return m, 'mixed'
    if re.search(r"\b(?:but|while|and|or|yet|despite|however|amid|although)\b", text, re.I):
        return None
    if m := _DISMISS.fullmatch(text):
        return m, 'positive' if m['verb'].lower() == 'grants' else 'negative'
    if m := _AGAINST.fullmatch(text):
        return m, 'positive'
    if m := _FDA.fullmatch(text):
        if re.search(r'\b(?:appeal|ban|rejection|withdrawal|warning|recall|suspension|complaint|'
                     r'challenge|objection|request to|petition|competitor|claim)\b', text, re.I):
            return None
        return m, 'positive' if m['verb'].lower() in ('clears', 'approves') else 'negative'
    if m := _RESULTS.fullmatch(text):
        return m, 'positive' if m['beat'] else 'negative'
    if m := _SALES.fullmatch(text):
        return m, 'negative'
    if m := _LICENSE.fullmatch(text):
        return m, 'negative' if m['verb'].lower() in ('loses', 'lost', 'surrenders') else 'positive'
    return None


def special_headline(title):
    return bool(_AGAINST.fullmatch(title) or _TENSION.fullmatch(title))


def contextual_review(row, ticker, title, review):
    """Return (handled, result). Never retry a rejected structured event as free text."""
    from news_stock_display import _actor
    from news_quality import source_facts

    polarity, _, evidence = review.partition('|')
    quote = ' '.join(evidence.split())
    if not 8 <= len(quote) <= 200:
        return True, None
    event = _event(title)
    if event:
        match, direction = event
        actor = match.groupdict().get('authority') or match['issuer']
        if (direction == polarity and _actor(row, ticker, match['issuer'])
                and quote in (title, title[len(actor):].strip())):
            return True, direction
        return True, None
    if update := _UPDATE.fullmatch(title):
        excerpt = ' '.join(source_facts(row)['source_excerpt'].split())
        fact = _event(excerpt) if quote == excerpt and 8 <= len(excerpt) <= 200 else None
        if (fact and polarity == fact[1] and _actor(row, ticker, update['issuer'])
                and _actor(row, ticker, fact[0]['issuer'])):
            return True, polarity
        return True, None
    return False, None
