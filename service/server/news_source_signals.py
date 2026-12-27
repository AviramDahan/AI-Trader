"""Bounded source-only rules shared by intake, queue selection and publication."""
import re
from decimal import Decimal, InvalidOperation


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
    r"(?:signs?|wins?|secures?|awards?) (?:a |an )?(?:(?:multi|[1-9]\d?|one|two|three|four|five)[- ]year |[\$€£][\d,.]+(?:[BMK]| (?:million|billion)) )*(?:supply |purchase |licensing )?(?:contract|agreement|order) (?:with|to|from) |"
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


_ESTIMATOR = r'(?:(?:security|industry|financial|independent) )?(?:analysts?|researchers?|experts?)'
_ESTIMATE_VERB = r'(?:estimat(?:e[sd]?|ing)|trac(?:e[sd]?|ing)|track(?:s|ed|ing)?|calculat(?:e[sd]?|ing)|project(?:s|ed|ing)?|put(?:s|ting)?|peg(?:s|ged|ging)?)'
_ESTIMATE_ACTOR = re.compile(rf"\b{_ESTIMATOR} (?:have |has )?{_ESTIMATE_VERB}\b", re.I)
_ESTIMATE_PASSIVE = re.compile(rf"\b(?:was |were )?{_ESTIMATE_VERB} by {_ESTIMATOR}\b", re.I)
_ESTIMATE_ATTRIBUTION = re.compile(
    rf"\b(?:according to {_ESTIMATOR}|{_ESTIMATOR}[’']s? (?:estimate|calculation|projection)(?:s)?)\b", re.I)
_LOSS_CONTEXT = re.compile(r'\b(?:cash|funds?|assets?|loss(?:es)?|lost|stol(?:e|en)|steal|'
                           r'breach|theft|hack\w*|cyber[ -]?attack)\b', re.I)
_AMOUNT = re.compile(
    r'(?<![\d.,])(?P<currency>[$€£])?\s*(?P<value>\d[\d,]*(?:\.\d+)?)'
    r'\s*(?P<scale>billion|million|thousand|bn|mn|[KMB]|מיליארד(?:ים|י)?|מיליו(?:ן|נ(?:ים|י))|מליו(?:ן|נ(?:ים|י))|אלפ(?:ים|י)|אלף)?'
    r'\s*(?P<suffix>USD|dollars?|euros?|pounds?|דולר(?:ים)?|אירו|ליש״ט)?(?!\w|[.,]\d)', re.I)
# Match a complete estimator predicate, and then require an amount-specific
# link. A distant mention of estimates (of the attack, not of dollars)
# is not evidence that a separate corporate assertion is an estimate.
_HE_ESTIMATE = re.compile(
    r'(?:לפי|על פי)\s+(?:הערכות|הערכת|הערכה|אומדן)(?:\s+(?:ה?אנליסטים|ה?חוקרים|ה?מומחים))?|'
    r'(?:לפי|על פי)\s+(?:ה?אנליסטים|ה?חוקרים|ה?מומחים)|'
    r'להערכת\s+(?:ה?אנליסטים|ה?חוקרים|ה?מומחים)|'
    r'(?:ה?אנליסטים|ה?חוקרים|ה?מומחים|חברות מחקר)\s+'
    r'(?:מתחקים|מתחקות|עוקבים|עוקבות|איתרו|מעריכים|מעריכות|זיהו|העריכו|אומדים|אמדו|מחשבים|חישבו|סבורים|צופים)')
_HE_CONFIRM = re.compile(
    r'אישר(?:ה|ו)?|אומת|מאומת|אישור|ודאי|בוודאות|אובדן מוכח|הפסד מוכח|'
    r'דיווח(?:ה|ו)?|הודיע(?:ה|ו)?|מסר(?:ה|ו)?|פרסמ(?:ה|ו)|אימת(?:ה|ו)?|הוד(?:ה|תה|ו)')
_HE_AMOUNT_LINK = re.compile(
    r'\s*[,]?\s*(?:(?:את|אחר|של|על|סך|הכול|הכל|גובה|בסך|בסכום|בהיקף|בשווי|בסביבות|בערך|כ|בכ|עד|לפחות|'
    # A copula is grammatical only as part of the amount's nominal
    # phrase, not a free pass for a neighbouring issuer assertion.
    r'(?:ש?ה?)(?:הפסד(?:ים|ה)?|נזק(?:ים)?|אובדן|סכום|שווי|היקף|כספים|כסף|נכסים|גניב(?:ה|ות))'
    r'(?:\s+(?:הוא|היא|הם|הן))?|'
    r'(?:ש?ה?)(?:נגנב(?:ו|ה)?|אבד(?:ו|ה)?|נלקח(?:ו|ה)?|מוערך|נאמד|חברה|כולל(?:ת|ים)?)|'
    r'עומד(?:ים|ת)?|מגיע(?:ים|ה)?|מסתכם|מסתכמים|הסתכם|הסתכמו|איבדה|הפסידה|'
    r'שנגנב(?:ו|ה)?|שאבד(?:ו|ה)?|שנלקח(?:ו|ה)?|שהסתכם|'
    r'ב|בכ|לכ|כ)[\s־-]+){0,12}\s*')
_HE_CONFIRMED_AMOUNT = re.compile(
    r'(?:אישר(?:ה|ו)?|אימת(?:ה|ו)?|דיווח(?:ה|ו)?|הודיע(?:ה|ו)?|מסר(?:ה|ו)?)'
    r'.{0,24}?(?:הסכום|הנתון|המספר|ההפסד|האובדן|ההערכה|האומדן)|'
    r'(?:הסכום|הנתון|המספר|ההפסד|האובדן|ההערכה|האומדן).{0,20}?'
    r'(?:אושר|אומת|מאומת|ודאי|מוכח)')
_CLAUSE = re.compile(r'[;!?\n]|(?<!\d)\.(?!\d)')


def _amounts(text):
    for match in _AMOUNT.finditer(text):
        if not (match['currency'] or match['scale'] or match['suffix']):
            continue
        unit = (match['scale'] or '').casefold()
        scale = (10**9 if unit.startswith(('b','מיליארד')) else
                 10**6 if unit.startswith(('m','מיליו','מליו')) else
                 10**3 if unit.startswith(('k','thousand','אלף','אלפ')) else 1)
        try:
            yield match, Decimal(match['value'].replace(',', '')) * scale
        except InvalidOperation:
            continue


def estimated_amounts_supported(title, excerpt, translated):
    """Every occurrence of a quoted analyst-estimated loss must keep its qualifier.

    Bind to the reported amount itself; a distant mention of an analyst or a
    qualifier in another sentence cannot turn the issuer's confirmed loss into
    an estimate. Never infer a loss amount merely from an unrelated percentage.
    """
    title, excerpt = title[:600], (excerpt or '')[:2000]
    if not _LOSS_CONTEXT.search(title + ' ' + excerpt):
        return True
    values = set()
    for sentence in (title, excerpt):
        for clause in _CLAUSE.split(sentence):
            # A revenue/valuation estimate in the same article isn't evidence
            # about the loss. Only use its own loss clause or a tracing clause
            # in the context of an actual loss named in the headline.
            if (not _LOSS_CONTEXT.search(clause) and
                    (not _LOSS_CONTEXT.search(title) or re.search(
                        r'\b(?:revenue|valuation|price target|earnings|market cap|sales|guidance)\b',clause,re.I))):
                continue
            for match in (*_ESTIMATE_ACTOR.finditer(clause), *_ESTIMATE_ATTRIBUTION.finditer(clause)):
                values.update(value for _, value in _amounts(clause[match.end():match.end()+100]))
                if _ESTIMATE_ATTRIBUTION.fullmatch(match.group()) and match.group().casefold().startswith('according to'):
                    values.update(value for _, value in _amounts(clause[max(0,match.start()-100):match.start()]))
            for match in _ESTIMATE_PASSIVE.finditer(clause):
                values.update(value for _, value in _amounts(clause[max(0,match.start()-100):match.start()]))
    if not values:
        return True
    from news_analyst_routing import CONTROLS
    for clause in _CLAUSE.split(CONTROLS.sub('', translated or '')):
        for match, value in _amounts(clause):
            if value not in values:
                continue
            # The attribution must govern the amount grammatically, not merely
            # occur near it. Do not allow a subsequent confirmation of that
            # same amount, or a company statement re-labelled as an estimate.
            before = clause[max(0,match.start()-120):match.start()]
            after = clause[match.end():match.end()+80]
            if _HE_CONFIRMED_AMOUNT.search(after):
                return False
            preceding = list(_HE_ESTIMATE.finditer(before))
            if preceding:
                link = before[preceding[-1].end():]
                # A comma directly after a stand-alone estimator verb is
                # ambiguous; an explicit 'according to' phrase can introduce
                # a comma-delimited attributed proposition.
                comma_bound = (not link.lstrip().startswith(',') or
                               preceding[-1].group().startswith(('לפי', 'על פי', 'להערכת')))
                if comma_bound and not _HE_CONFIRM.search(link) and _HE_AMOUNT_LINK.fullmatch(link + ' '):
                    continue
            if (re.match(r'[,\s־-]*(?:לפי|על פי)\s+(?:הערכת|הערכות|הערכה|אומדן|אנליסטים|חוקרים)', after)
                    and not _HE_CONFIRM.search(before)):
                continue
            return False
    return True


def incident_copy_supported(title, translated):
    """Prevent the headline from converting an estimate or risk into confirmed loss."""
    kind = incident(title)
    if kind == 'reported_attack_possible_exposure':
        if not re.search(r"(?:עלול|עשוי|ייתכן|חשש|סיכון|אפשרות|פוטנציאל|ייתכנו|אולי)", translated):
            return False
    return estimated_amounts_supported(title, '', translated)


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


_CONTRACT_LINK = re.compile(r'\b(?:contract|order|agreement) (?:with|from|to) $', re.I)
_COUNTERPARTY_ROLE = re.compile(
    r'\b(?:supplier|vendor|customer|client|partner|distributor|company|contractor|retailer|'
    r'manufacturer|firm|provider|reseller|operator)\b', re.I)
_PARTY_PREFIX = re.compile(r'^(?:a|an|the|its|their|another|one|unnamed|undisclosed)\b', re.I)
_PARTY_MODIFIERS = re.compile(
    r'^(?:(?:major|leading|global|local|large|regional|international|strategic|existing|new|key|'
    r'longtime|chip|software|cloud|technology|equipment|electronics|semiconductor|services)\s+)*$', re.I)


def _generic_counterparty(terms):
    # Inspect the noun phrase before contract terms, not just the first word.
    # "a chip supplier" and "its longstanding software vendor" have no
    # identified party. A named role followed by a proper name is different.
    party = re.split(r'\s+(?:as|to|for|on|in|with|and|after|from|over|under)\s+|[,;:]', terms, 1, flags=re.I)[0].strip(' .')
    role = _COUNTERPARTY_ROLE.search(party)
    if not role:
        # A definite article may introduce a named public body; don't
        # turn 'the Department of Defense' into an anonymous supplier.
        if party.casefold().startswith('the '):
            return not bool(re.match(r'the [A-Z]', party))
        return bool(_PARTY_PREFIX.match(party))
    tail = party[role.end():].strip()
    if tail:
        named = re.sub(r'^(?:named|called)\s+', '', tail, flags=re.I)
        return not bool(re.fullmatch(r"[A-Z][\w&.'-]*(?: [A-Z][\w&.'-]*){0,5}", named))
    prefix = party[:role.start()].strip()
    # Preserve a properly named legal company, not a descriptive role.
    legal_name = re.sub(r'^The ', '', prefix)
    if (role.group() == 'Company' and legal_name
            and not _PARTY_PREFIX.match(legal_name) and not _PARTY_MODIFIERS.fullmatch(legal_name + ' ')
            and re.fullmatch(r"[A-Z][\w&.'-]*(?: [A-Z][\w&.'-]*){0,6}", legal_name)):
        return False
    return True


_CONTRACT_SCALE = re.compile(r'(?:[$€£]\s*\d[\d,.]*\s*(?:million|billion|mn|bn|[MB])\b|'
                             r'\b(?:(?:multi|[1-9]\d?|one|two|three|four|five)[- ]year|long[- ]term|exclusive|government contract)\b|'
                             r'\bfor (?:[1-9]\d?|two|three|four|five) years\b)', re.I)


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
    # A generic supplier/customer is not a material event merely because
    # the lead issuer is watched. Keep named counterparties or actual terms.
    if _CONTRACT_LINK.search(title[:action.start('terms')]) and _generic_counterparty(terms):
        if not _CONTRACT_SCALE.search(title):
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
