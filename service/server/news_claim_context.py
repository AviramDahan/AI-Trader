"""Source-only rendering for reported positions, consensus, amendments and public spending."""
import re

_NAME = r"[A-Z][\w&.’-]*(?: [A-Z][\w&.’-]*){0,4}?"
_NUM = r"\d+(?:\.\d+)?"
_PERIOD = r"(?:Q[1-4](?: \d{4})?|(?:first|second|third|fourth) quarter(?: of \d{4})?)"
_DATE = r"(?:[A-Za-z]{3,9} \d{1,2}(?:,? \d{4})?|\d{4}-\d\d-\d\d)"
_HOLDING = re.compile(
    rf"({_NAME}) (?i:(raises?|increases?|boosts?|cuts?|reduces?|raised|increased|boosted|reduced) "
    rf"(?:its )?(stake|position|holdings) in )({_NAME})(?: \([A-Z.]+\))? (?i:by ({_NUM})% "
    rf"(?:during|in) (?:the )?({_PERIOD}))(?:,? (?i:as of) ({_DATE}))?\.?")
_FILING = re.compile(rf"(?:The )?(?:13F |regulatory )?(?:filing|report) (?:was )?(?:filed|submitted) (?:on )?({_DATE})\.?", re.I)
_AMEND = re.compile(
    rf"({_NAME}) (?i:(?:wins|receives|secures|gets|awarded|is awarded) (?:a )?\$({_NUM})\s*"
    r"(million|billion|mn|bn|m|b) (?:contract (modification|amendment|increase|extension)|"
    r"(modification|amendment|increase|extension) (?:of|to) (?:an? |the )?(?:existing )?contract))\.?")
_CONSENSUS = re.compile(
    rf"({_NAME})(?:['’]s)? (?i:(?:publishes |releases )?(?:company[- ]compiled )?(?:analyst[s’']* )?"
    rf"consensus (?:estimates? |forecast )?(?:points to |sees |expects )?({_NUM})% (?:yoy|year[- ]over[- ]year) "
    rf"(growth|increase|decline|drop) in (?:({_PERIOD}) )?(deliveries|sales|revenue|earnings))\.?")
_POLICY = (r"(?:state planner|finance ministry|treasury|government|ministry of finance)")
_FUNDS = r"(?:special |ultra[- ]long(?:[- ]term)? |long[- ]term )*(?:sovereign|government|treasury) bonds?(?: funds| proceeds)?"
_USE = r"(?:(?:consumer goods )?trade[- ]ins?|trade[- ]in (?:subsidies|program(?:me)?|scheme)|consumer subsidies|fiscal stimulus|infrastructure spending)"


_AWARD_REF = re.compile(
    r"(?:This|The) (?:award|contract) is (?:a modification|an amendment|an extension) "
    r"(?:of|to) (?:an |the )existing contract(?:\.|$)", re.I)
_BARE = re.compile(rf"({_NAME}) (?i:(wins|receives|secures|gets|is awarded) (?:a )?"
                   rf"(\${_NUM}\s*(?:million|billion|mn|bn|m|b)) contract)\.?")
_COMPILED = re.compile(r"company[- ]compiled|\bthe company (?:has )?compiled (?:the |these )?estimates\b", re.I)


def fiscal_action(title, *, routing=False):
    from news_macro_routing import _AREA_NAME
    match = re.match if routing else re.fullmatch
    return match(
        rf"({_AREA_NAME}) ({_POLICY})(?: says it has| has|:)? "
        rf"(allocates?|allocated|earmarks?|earmarked|issues?|issued) ({_NUM}) (million|billion) "
        rf"(yuan|yen|euros?|dollars?|rupees?) (from|in|of) ({_FUNDS}) (?:for|to fund) (?:(\d{{4}}) )?({_USE})(?=$|[.,;: —])\.?",
        ' '.join(title.split()), re.I)


def claim_copy(title, excerpt):
    """Only collapse a single bounded claim. Keep compound stories on full translation."""
    if len(title) > 300:
        return None
    if not excerpt or excerpt == title:
        from news_inventory_print import inventory_copy
        if copy := inventory_copy(title, excerpt):
            return copy
        from news_macro_routing import regional_pmi
        if m := regional_pmi(title):
            estimate = f", תחזית {m['forecast']}" if m['forecast'] else ''
            return (f"מדד מנהלי הרכש (PMI) — {m['country']} {m['area']}: "
                    f"בפועל {m['actual']}{estimate}, קודם {m['prior']}")
        from news_headline_roles import limited_claim
        if copy := limited_claim(title):
            return copy
    from news_output_series import output_copy
    if output := output_copy(dict(title=title, source_excerpt=excerpt)):
        return output
    body = '' if excerpt == title else excerpt
    if m := _HOLDING.fullmatch(title):
        holder, change, _, issuer, pct, period, at = m.groups()
        filed = _FILING.fullmatch(body)
        if body and not filed:
            return None
        verb = 'צמצמה' if change.lower().startswith(('cut', 'reduc')) else 'הגדילה'
        date = f', נכון ל־{at}' if at else ''
        filing = f'. הדיווח הוגש ב־{filed[1]}' if filed else ''
        return f'לפי הדיווח על {period}{date}, {holder} {verb} את החזקתה ב־{issuer} ב־{pct}%{filing}'
    # A generic award title may be qualified by an explicit same-award reference.
    if _AWARD_REF.fullmatch(body) and (bare := _BARE.fullmatch(title)):
        role = 'extension' if 'extension' in body.lower() else 'modification'
        title = f'{bare[1]} {bare[2]} {bare[3]} contract {role}'
        body = ''
    if body:
        return None
    if m := _AMEND.fullmatch(title):
        issuer, amount, unit, role, alt = m.groups()
        scale = 'מיליארד' if unit.lower().startswith('b') else 'מיליון'
        kind = {'increase': 'הגדלה של חוזה קיים', 'extension': 'הארכת חוזה קיים'}.get(
            (role or alt).lower(), 'שינוי בחוזה קיים')
        return f'{issuer} · {kind} בהיקף של {amount} {scale} דולר'
    if (m := _CONSENSUS.fullmatch(title)) and re.search(r'\banalysts?\b', title, re.I):
        issuer, pct, direction, period, metric = m.groups()
        name = dict(deliveries='מסירות', sales='מכירות', revenue='הכנסות', earnings='רווחים')[metric.lower()]
        move = 'ירידה' if direction.lower() in ('drop', 'decline') else 'עלייה'
        span = ' ב־' + period if period else ''
        by = ' שריכזה החברה' if re.search(r'company[- ]compiled', title, re.I) else ''
        return f'{issuer} · לפי קונצנזוס האנליסטים{by} צפויה {move} של {pct}% ב{name}{span} לעומת התקופה המקבילה אשתקד'
    if m := fiscal_action(title):
        country, source, verb, amount, unit, money, relation, bonds, year, use = m.groups()
        issue = verb.lower().startswith('issu')
        if issue and relation.lower() == 'from':
            return None
        scale = 'מיליארד' if unit.lower() == 'billion' else 'מיליון'
        currency = {'yuan':'יואן','yen':'ין','euro':'אירו','dollar':'דולר','rupee':'רופי'}[money.lower().rstrip('s')]
        purpose = {'trade': 'תוכנית טרייד־אין', 'consumer': 'סבסוד לצרכנים',
                   'infrastructure': 'השקעה בתשתיות', 'fiscal': 'תמרוץ תקציבי'}[re.split('[ -]', use.lower())[0]]
        if 'trade' in use.lower():
            purpose = 'תוכנית טרייד־אין למוצרי צריכה' if 'consumer goods' in use.lower() else 'תוכנית טרייד־אין'
        when = f' לשנת {year}' if year else ''
        action = 'הנפקת אג״ח ממשלתיות בסך' if issue else 'הקצאת כספי אג״ח ממשלתיות בסך'
        authority = {'state planner':'רשות התכנון', 'finance ministry':'משרד האוצר',
                     'ministry of finance':'משרד האוצר', 'treasury':'האוצר', 'government':'הממשלה'}[source.lower()]
        return f'{country} · {authority} · {action} {amount} {scale} {currency} למימון {purpose}{when}'


def context_missing(title, excerpt, text):
    """Protect explicit roles in richer source material too, without treating feed age as event time."""
    if len(title) > 300:
        return False
    if m := _HOLDING.fullmatch(title):
        q = m[6].lower().split()[0]
        quarters = {'first':'1', 'second':'2', 'third':'3', 'fourth':'4'}
        index = quarters.get(q, q[-1])
        word = ('ראשון', 'שני', 'שלישי', 'רביעי')[int(index)-1]
        if not re.search(rf'Q{index}\b|רבעון (?:ה?{word}|{index})|{q} quarter', text, re.I):
            return True
    if _AMEND.fullmatch(title) or (_BARE.fullmatch(title) and _AWARD_REF.match(excerpt)):
        if not re.search('שינוי|תיקון|הגדל|הארכ|עדכון|תוספת', text) or 'חוזה חדש' in text:
            return True
    if (m := _CONSENSUS.fullmatch(title)) and re.search(r'\banalysts?\b', title, re.I):
        issuer = re.escape(m[1])
        if 'אנליסט' not in text or re.search(
                rf'תחזית (?:החברה|{issuer})|(?:החברה|{issuer}) (?:צופה|חזתה|מעריכה|חוזה)\b', text, re.I):
            return True
        if _COMPILED.search(title + ' ' + excerpt) and not re.search(r'ריכז|אספ|קיבצ|ליקט', text):
            return True
    if m := fiscal_action(title, routing=True):
        if m[3].lower().startswith('issu'):
            return not re.search('הנפק|הנפיק', text)
        return not re.search('הקצא|הקצ[הת]|הקצו|ייעד|הוקצ', text)
    return False
