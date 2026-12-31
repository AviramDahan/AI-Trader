"""Narrow headline evidence for prospective events, not completed actions."""
import re

_NAME = r"[A-Z][\w&.'’-]*(?: [A-Z][\w&.'’-]*){0,4}"
_RECALL = re.compile(rf"({_NAME}) (?i:faces (?:a )?(?:potential|possible) recall of "
                     r"(\d+(?:\.\d+)?) (million |thousand )?vehicles\.?)")
_WEBCAST = re.compile(rf"({_NAME}) (?i:to host (?:a )?webcast and conference call on "
                      r"(first|second|third|fourth) quarter( and full year)? (20\d\d) financial results\.?)")
_PURCHASE = re.compile(rf"({_NAME}) (?i:to (?:buy|acquire)) ([$€£])(\d+(?:\.\d+)?) "
                       rf"(?i:(million|billion) of) ({_NAME}) ([A-Z]{{2,6}}) (?i:(scanners|systems|machines|processors|servers|chips|vehicles) through) (20\d\d)\.?")
_GAP = re.compile(rf"(?i:after) {_NAME}['’]s (?i:cut), {_NAME} (?i:stock has a "
                  r"[$€£]\d+(?:\.\d+)? (?:million|billion) gap to fill\.?)")


def purchase_key(title):
    """Only compare like-for-like original currency, scope and delivery window."""
    from decimal import Decimal
    text = ' '.join(title.split())
    # Parenthesized FX quotes are secondary, never infer the original amount.
    text = re.sub(r"(?<=billion) \((?:~|about )?[$€£]\d+(?:\.\d+)? billion\)(?= of )",
                  "", text, flags=re.I) if re.search(
        r"([$€£])\d+(?:\.\d+)? billion \((?:~|about )?(?!\1)[$€£]", text, re.I) else text
    estimated = re.search(r'(?i:to (?:buy|acquire) an estimated) (?=[$€£])', text)
    if estimated:
        text = text[:estimated.start()] + 'to buy ' + text[estimated.end():]
    m = _PURCHASE.fullmatch(text)
    if not m or not limited_claim(text):
        return None
    buyer, currency, value, scale, seller, product, kind, year = m.groups()
    return (buyer.casefold(), seller.casefold(), product, kind.casefold(), year, currency,
            str(Decimal(value).normalize()), scale.lower(), bool(estimated))


def ambiguous_gap(title):
    return bool(_GAP.fullmatch(title))


def limited_claim(title):
    if re.search(r'\b(?:if|denies|not|could|says|may|rumor|might|reportedly)\b', title, re.I):
        return None
    if m := _RECALL.fullmatch(title):
        unit = {'million': ' מיליון', 'thousand': ' אלף', '': ''}[(m[3] or '').strip().lower()]
        return f'{m[1]} עשויה להידרש לקריאה לתיקון של {m[2]}{unit} כלי רכב'
    if m := _WEBCAST.fullmatch(title):
        quarter = dict(first='הראשון', second='השני', third='השלישי', fourth='הרביעי')[m[2].lower()]
        year = ' ולשנה כולה' if m[3] else ''
        return f'{m[1]} תקיים שיחת ועידה ושידור מקוון בנושא התוצאות לרבעון {quarter} של {m[4]}{year}'
    if m := _PURCHASE.fullmatch(title):
        scale = 'מיליון' if m[4].lower() == 'million' else 'מיליארד'
        currency = {'$': 'דולר', '€': 'אירו', '£': 'ליש״ט'}[m[2]]
        goods = {'scanners': 'סורקי', 'systems': 'מערכות', 'machines': 'מכונות',
                 'processors': 'מעבדי', 'servers': 'שרתי', 'chips': 'שבבי', 'vehicles': 'כלי רכב מסוג'}
        return (f'{m[1]} צפויה לרכוש {goods[m[7].lower()]} {m[6]} של {m[5]} '
                f'בהיקף {m[3]} {scale} {currency} עד סוף {m[8]}')
    return None
