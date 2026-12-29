"""Bounded, source-only checks shared by public translation and final copy."""
import re
from decimal import Decimal

from news_analyst_routing import CONTROLS


_AMOUNT = re.compile(r'(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*'
                     r'(billion|bn|bcf|מיליארד(?:ים)?|million|מיליון|מיליונים|mmcf)\b', re.I)
_PRODUCER = re.compile(r'\b(?:PPI(?! Holdings)|producer price(?:s| index)?)\b', re.I)
_CONSUMER = re.compile(r'\b(?:CPI|consumer price(?:s| index)?)\b', re.I)
_BRENT = re.compile(r'\bBrent\b.*(?:\bbbl\b|\bbarrel\b)', re.I)
_TAIL = re.compile(r'(?:\s(?:של|את|כאשר|בגלל|בעקבות|עבור|בין|על פי|אך|בעוד|לפי|לקראת)|[,;…]|\.{3})$')


def _scales(text):
    return {(Decimal(whole.replace(',', '') + fraction), unit.lower().startswith(('b', 'מיליארד')))
            for whole, fraction, unit in _AMOUNT.findall(text)}


def repair_reinvestment(source, draft):
    if not isinstance(draft, dict) or not re.search(r'\binvestors who reinvested\b', source, re.I):
        return
    for key in ('title_he', 'summary_he'):
        if isinstance(draft.get(key), str):
            draft[key] = re.sub(r'משקיעים ש(?:שיקמו|שקמו|שוקמו) (?=(?:את )?ה?דיבידנד)',
                                'משקיעים שהשקיעו מחדש ', draft[key])


def repair_wire_terms(source, draft):
    """Correct attested mistranslations without dating a relayed quote."""
    title = draft.get('title_he') if isinstance(draft, dict) else None
    if not isinstance(title, str):
        return
    if re.search(r'\bphysical(?:\s+|\s*[-‐‑‒–—]\s*)AI\b', CONTROLS.sub('', source), re.I):
        physical_ai = rf'\b(AI{CONTROLS.pattern}*\s+{CONTROLS.pattern}*ה?)פיזיאליסי\b'
        title = re.sub(physical_ai, r'\1פיזי', title, flags=re.I)
    if re.search(r'\banthracite coal\b', source, re.I):
        title = re.sub(r'פחם אנתריט\b', 'פחם אנתרציט', title)
    if re.search(r'\bsuffer(?:s|ed)? (?:a )?cyber[- ]?attack\b', source, re.I):
        title = re.sub(r'\bסטתה למתקפת סייבר\b', 'נפלה קורבן למתקפת סייבר', title)
    # The feed timestamp does not establish the signing date. Keep the
    # speaker's first person inside the attributed statement.
    if re.match(r'^(?:President )?Trump:\s*(?:I )?have just signed\b', source, re.I):
        title = re.sub(r'^(טראמפ|הנשיא טראמפ):\s*(חתמתי זה עתה .+)$',
                       r'לפי הדיווח, \1 אמר: ״\2״', title)
    draft['title_he'] = title


def fix_oil_terms(source, draft):
    """Only replace mistranslated units explicitly present in a single oil quote."""
    if not _BRENT.search(source) or not isinstance(draft, dict):
        return
    for key in ('title_he', 'summary_he'):
        text = draft.get(key)
        if isinstance(text, str) and re.search(r'\bBrent\b|ברנט', text, re.I):
            draft[key] = re.sub(r'נפט גריד(?=\s*\(Brent\))', 'נפט ברנט', text, flags=re.I).replace(
                'דולר לגלובל', 'דולר לחבית')


def unattributed_valuation(source, text):
    return bool(re.search(r"\bI(?:['’]d| would) pay\b", source, re.I)
                and re.search(r'הייתי\s+(?:מוכ(?:ן|נה) לשלם|משלם|משלמת)', CONTROLS.sub('', text)))


def copy_feedback(title, excerpt, text):
    """Return repair instructions, never a guessed event, actor or number."""
    text = CONTROLS.sub('', text).strip()
    source = title + ' ' + excerpt
    from news_opinion_evidence import fare_feedback

    from news_commodity_units import unit_feedback
    from news_valuation_evidence import valuation_feedback
    from news_contract_evidence import contract_feedback
    from news_fiscal_context import fiscal_feedback
    from news_legal_evidence import legal_feedback
    from news_share_roles import share_feedback
    if feedback := share_feedback(title, excerpt, text):
        return feedback
    if feedback := legal_feedback(title, text, excerpt):
        return feedback
    if feedback := fiscal_feedback(title, excerpt, text):
        return feedback
    if feedback := contract_feedback(title, excerpt, text):
        return feedback
    if feedback := valuation_feedback(title, excerpt, text):
        return feedback
    if feedback := unit_feedback(title, excerpt, text):
        return feedback
    if feedback := fare_feedback(title, text, excerpt):
        return feedback
    if unattributed_valuation(source, text):
        return 'Attribute the valuation to the author in third person. Do not speak as the investor.'
    if (re.search(r'\bdividend\b', title, re.I)
            and re.search(r'(?:רק כעת|זה עתה|הרגע|ממש עכשיו)\s+(?:העל|הגדיל|הפחית|קיצ|הכריז)', text)
            and not re.search(r'\b(?:just|now)\s+(?:raised|boosted|increased|hiked|cut|reduced|declared|announced)\b', title, re.I)):
        return 'Do not add immediate recency to a dividend event. Preserve the source period.'
    if (re.search(r'\bsuppliers?\b', title, re.I)
            and not re.search(r'\bskepti(?:c|cal|cs|cism)\b', source, re.I)
            and re.search(r'(?<!\w)ספקנ(?:י|ים|יות|ית)(?!\w)', text)):
        return ('Translate supplier as ספק or ספקית, suppliers as ספקים or ספקיות; '
                'keep the supplier, its customers, and their actions distinct, without inventing names.')
    if re.search(r'\breinvest(?:ed|ing|ment)?\b', source, re.I) and re.search(
            r'ש(?:שיקמו|שקמו|שוקמו) (?:את )?ה?דיבידנד', text):
        return 'Use השקיעו מחדש for reinvested dividends. Keep each return tied to its period.'
    if _TAIL.search(text.partition('\n')[0].rstrip()) or _TAIL.search(text):
        return 'Finish the Hebrew sentence from the source. Do not clip a sentence or guess missing content.'
    eps = re.search(r'\bEPS (Up|Down) (\d+(?:\.\d+)?)%', title, re.I)
    if eps:
        for direction, change in re.findall(
                r'(?:רווח למניה|EPS)\s+(עלה|ירד|צמח|גדל|זינק|נפל) ב[-־ ]?(\d+(?:\.\d+)?)%', text, re.I):
            if ((direction in ('ירד', 'נפל')) != (eps[1].lower() == 'down')
                    or Decimal(change) != Decimal(eps[2])):
                return 'Preserve the exact reported EPS percentage and direction.'
    if _PRODUCER.search(title) and not _CONSUMER.search(source) and re.search(
            r'מדד ה?מחירים לצרכ(?:ן|נים)|\bCPI\b', text, re.I):
        return 'Producer prices (PPI) are מדד המחירים ליצרן. Preserve all percentages, periods and signs.'
    if _CONSUMER.search(title) and not _PRODUCER.search(source) and re.search(
            r'מדד ה?מחירים ליצר(?:ן|נים)|\bPPI\b', text, re.I):
        return 'Consumer prices (CPI) are מדד המחירים לצרכן. Preserve all percentages, periods and signs.'
    if re.search(r'\b(?:US|U\.S\.?|United States)\b', title) and not re.search(
            r'\bIsrael|ישראל', source, re.I) and re.search(r'(?<!\w)[ובכלמהש]{0,2}ישראל(?:י[תום]?)?\b', text):
        return 'Preserve United States as ארה״ב. Do not substitute the country of the reader.'
    given = _scales(source)
    if given and any((n, not scale) in given for n, scale in _scales(text) - given):
        return 'Match figure and scale. Keep million and billion distinct. Bcf means מיליארד רגל מעוקבת.'
    if _BRENT.search(title) and re.search(r'נפט גריד|דולר לגלובל', text):
        return 'Use נפט ברנט for Brent and דולר לחבית for dollars per barrel.'
    if re.search(r'after[- ]hours', source, re.I) and 'במסחר שלא היה שעות' in text:
        return 'After-hours trading is מסחר שלאחר שעות הפעילות.'
    if re.search(r'dividend yield', title, re.I) and '%' in text and not re.search(r'תשוא|yield', text, re.I):
        return 'Identify the percentage explicitly as dividend yield (תשואת דיבידנד).'
    if re.search(r'\b(?:maximum(?: possible)?|potential) fine|fine of up to', title, re.I) and re.search(
            r'הטיל(?:ה|ו)? קנס|נקנס[הו]? ב', text) and not re.search(r'תקר|לכל היותר|עשוי|עלול|עד ', text):
        return 'A possible maximum fine is a ceiling. Do not claim an actual fine.'
    if re.search(r'\b(?:policy rate|target for the overnight rate)\b', source, re.I):
        rates = re.findall(r'\b(?:policy rate|target for the overnight rate)\s+(?:at|to|of)\s+(\d+(?:\.\d+)?)%', source, re.I)
        shown = re.findall(r'ריבית (?:המדיניות|הלילה)(?: נותרה| עומדת)?(?: על| של| ל[-־]?| ב[-־]?)?\s*(\d+(?:\.\d+)?)%', text)
        if rates and {Decimal(r) for r in shown} - {Decimal(r) for r in rates}:
            return 'Do not switch the policy rate and bank rate. Keep the original decision period and rate labels.'
    if re.search(r'companion diagnostic', title, re.I) and re.search(r'אישור|אישר|אושר', text) and not re.search(
            r'בדיק|אבחו|דיאגנוסט|diagnostic|CDx', text, re.I):
        return 'Identify approval of the companion diagnostic explicitly. Do not imply a new drug approval.'
    if re.search(r'\bnet (?:after|of)\b', source, re.I):
        net = re.search(r'\$([\d.,]+)\s*(?:million|billion|[mb])?\s+net\b', source, re.I)
        if net and re.search(rf'(?:הכולל|בסך הכל|סך הקנס)[^\d\n]{{0,18}}{re.escape(net[1])}(?!\d)', text):
            return 'Separate the gross amount from the net amount after credits.'
    if re.match(r'(?:📰\s*)?אני (?:ממליץ|ממליצה|מציע|מציעה)\b', text):
        return 'Attribute any recommendations to the source rather than speaking in the first person.'
    # Ticker-qualified mixed-case brands are particularly prone to turning
    # into unrelated Hebrew words. Keep either the symbol or the source name.
    if issuer := re.match(r'^([A-Z][a-z]+[A-Z][A-Za-z]+) \(([A-Z]{2,5})\)', title):
        if not re.search(rf'\b(?:{issuer[1]}|{issuer[2]})\b', text, re.I):
            return 'Keep the original company name or ticker in Latin script.'
    return None
