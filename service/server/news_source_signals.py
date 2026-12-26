"""Bounded source-only rules shared by intake, queue selection and publication."""
import re


_AWARD = re.compile(r"\b(?:wins?|won|named|voted|crowned)\b.{0,42}\b(?:CEO|executive|leader|entrepreneur|brand|company) of the year\b", re.I)
_AWARD_COMPARISON = re.compile(r"\b(?:last|previous|prior) winner[’']s (?:stock|shares?)\b", re.I)
_SCHOOL = re.compile(r"\b(?:test scores|student achievement|school rankings|reading proficiency)\b", re.I)
_ADVICE = re.compile(r"\b(?:now is|is (?:not |never )?(?:the |a )?(?:right |wrong |good |best )?time to|should you|why (?:I|you) (?:would|should))\s+(?:not |still )?(?:buy|sell|hold)\b", re.I)
_ACTION = re.compile(r"\b(?:upgrades?|downgrades?|raises?|cuts?|lowers?)\s+[^?!.;]{1,65}\s+(?:from |to |price target)|\b(?:earnings|operating profit|revenue|contracts?|acquisition|regulator|layoffs?|funding|guidance)\b", re.I)
_DOUBT = re.compile(r"\b(?:unconfirmed|rumou?rs?|reportedly|denies|denied|never|not|no|may|might|could|if|possible|alleged|previously|last year|in 20\d\d|simulation|drill|hoax|disputed|false|retracts?|corrects?)\b|\?", re.I)
_THEFT = re.compile(r"\b[A-Z][\w&.-]+(?: [A-Z][\w&.-]+){0,3} (?:says|confirms|discloses) (?:a |its )?(?:platform |security |software )?(?:bug|breach|flaw) (?:let|allowed) (?:attackers|hackers) (?:to )?(?:take|steal|withdraw) (?:its |the )?(?:corporate|company|customer) (?:cash|funds|assets)\b")
_SECTOR = re.compile(r"\b(?:[1-9]\d{1,3}) (?:\w+ ){0,2}(?:payment firms|banks|insurers|telecom operators) (?:were )?hit by (?:an? |AI )?cyberattacks?\b.{0,60}\b(?:steal|stole|stolen|suspend|suspended)\b", re.I)
_EXPOSURE = re.compile(r"\b(?:telecom|banking|insurance|payment) (?:company|group|operator|provider) [‘'\"]?[A-Z][\w.-]+[’'\"]? (?:was )?hit by (?:a )?cyberattack,? potentially exposing (?:its )?customers?[’']? .{0,80}\b(?:account numbers|passwords|payment details)\b")
_COMMERCIAL = re.compile(
    r"^(?P<actor>[\w&.' -]{2,65}?)\s+(?:"
    r"(?:signs?|wins?|secures?|awards?) (?:a |an )?(?:multi-year |[\$€£][\d,.]+(?:[BMK]| (?:million|billion)) )*(?:supply |purchase |licensing )?(?:contract|agreement|order) (?:with|to|from) |"
    r"(?:selects|chooses) (?=[^.;?!]{2,65} (?:as (?:its )?(?:sole |exclusive )?supplier|to supply))|"
    r"(?:receives|obtains|loses) (?:an? )?(?:export licen[cs]e|regulatory approval) (?:for|to) |"
    r"(?:begins|starts) (?:commercial |volume )?shipments of |"
    r"(?:raises|cuts|lowers) (?:its )?(?:full-year|quarterly|FY\d{2,4}) (?:revenue|earnings) (?:guidance|forecast) to )(?P<terms>[^;?!]{2,150})", re.I)
_CONTEXT = re.compile(r"\b(?:amid|as shares|while|compared|unlike|despite|rumou?red|expects|plans to|aims to|seeks|potential|talks|non-binding|revisits)\b", re.I)
_COMMENT = re.compile(r"\b(?:my take|in my view|why I|opinion|what I think|I believe|my prediction|I would|here's why)\b", re.I)


def noise(title, excerpt=''):
    text = title[:600]
    if not (_AWARD.search(text) or _SCHOOL.search(text) or _ADVICE.search(text)):
        return None
    # Financial history in the body is not a new issuer event in a
    # headline framed as an award and last-winner stock comparison.
    if _AWARD.search(text) and _AWARD_COMPARISON.search(text) and not _ACTION.search(text):
        return 'public_news_award_comparison'
    if _ACTION.search(text) or _ACTION.search((excerpt or '')[:1000]):
        return None
    if _AWARD.search(text):
        return 'public_news_award_comparison'
    if _SCHOOL.search(text) and not re.search(r'\b(?:economy|education stocks?|market share|spending|budget|sales|invests?)\b', text, re.I):
        return 'public_news_non_market_education'
    if _ADVICE.search(text):
        return 'public_news_trading_opinion'
    return None


def incident(title, excerpt=''):
    text = ' '.join(title[:600].split())
    if _DOUBT.search(text + ' ' + excerpt[:2000]):
        return None
    if _THEFT.search(text) or _SECTOR.search(text):
        return 'reported_cyber_disruption'
    if _EXPOSURE.search(text):
        return 'reported_attack_possible_exposure'
    return None


def incident_copy_supported(title, translated):
    """Prevent the headline from converting an estimate or risk into confirmed loss."""
    kind = incident(title)
    if kind == 'reported_attack_possible_exposure':
        return bool(re.search(r"(?:עלול|עשוי|ייתכן|חשש|סיכון|אפשרות|פוטנציאל|ייתכנו|אולי)", translated))
    if kind and re.search(r"\banalysts? (?:trace|estimate|track)\b", title, re.I):
        if not re.search(r"\d", translated):
            return True
        return bool(re.search(r"(?:אנליסטים|חוקרים|לפי הערכות).{0,45}(?:מתחק|עוקב|איתר|מעריכ|זיהו|העריכ|אומד)", translated))
    return True


_RENEWAL = re.compile(
    r"^(?P<first>[A-Z][\w&.'-]*(?: [A-Z][\w&.'-]*){0,4}) "
    r"(?i:renews|extends|has renewed|has extended) "
    r"(?P<type>(?i:(?:non-US |global |exclusive )?(?:search(?: distribution)?|distribution|"
    r"supply|manufacturing|licensing|cloud services|content licensing|procurement))) "
    r"(?i:deal|agreement|contract) (?i:with) "
    r"(?P<second>[A-Z][\w&.'-]*(?: [A-Z][\w&.'-]*){0,4}) "
    r"(?P<term>(?i:(?:through|until) next year|for (?:[1-9]\d?|two|three|four|five) years))\.?$")


def renewal(title):
    """Require two named parties, the contract object and an explicit renewal term."""
    match = _RENEWAL.fullmatch(title)
    if not match or _DOUBT.search(title) or _CONTEXT.search(title):
        return None
    parties = (match['first'], match['second'])
    if any(re.search(r'\b(?:client|supplier|partner|subsidiary|rival|company|vendor|customer|firm|banking group)\b',
                     party, re.I) for party in parties) or parties[0].casefold() == parties[1].casefold():
        return None
    return (*parties, match['type'], match['term'])


def issuer_action(title, subject):
    if len(title) > 300 or _DOUBT.search(title) or _CONTEXT.search(title):
        return False
    if event := renewal(title):
        return any(subject(party) for party in event[:2])
    action = _COMMERCIAL.fullmatch(title.strip())
    if not action:
        return False
    actor, terms = action['actor'], action['terms']
    if re.search(r"\b(?:after|supplier of|customer of|partner of|competitor of|rival|before|affiliate of|like)\b", actor, re.I):
        return False
    if re.search(r"\b(?:supplier|client|vendor|customer|peer|partner|could|would|will|expected|might|to|report|says)\b", actor, re.I):
        return False
    if re.search(r"\b(?:explore|unnamed|potential|an? customer|undisclosed|in talks)\b", terms, re.I):
        return False
    if subject(actor):
        return True
    # Counterparty must be explicitly bound to the contract, not a peer in the tail.
    party = re.split(r'\s+(?:as|to|for|on|in|with|and|after|from|over|under)\s+|[,;:]', terms, 1, flags=re.I)[0]
    return bool(re.search(r'\b(?:(?:contract|order|agreement) (?:with|from|to)|selects|chooses) $', title[:action.start('terms')], re.I)
                and re.fullmatch(r"[\w&.' -]{2,55}", party) and subject(party))


def opinion_candidate(title, excerpt):
    return bool(_COMMENT.search(title) and not _ACTION.search(title + ' ' + excerpt)
                and not incident(title, excerpt) and not re.search(r'\d|[$€£]', title))


def quoted_opinion(title, excerpt, quote):
    return bool(isinstance(quote, str) and 5 <= len(quote) <= 120 and quote in title
                and _COMMENT.search(quote) and opinion_candidate(title, excerpt))
