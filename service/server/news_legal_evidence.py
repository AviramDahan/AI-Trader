"""Keep the closing of a settlement fund distinct from a new settlement or award."""
import re
from decimal import Decimal

from news_analyst_routing import CONTROLS
from news_contract_evidence import _MONEY, _SCALE


# Require a direct fund object. Closing a case involving a fund is a different event.
_CLOSURE = re.compile(
    r'\b(?:closes|closed|shuts down|winds up|wound up|orders? (?:the )?closure of)\s+'
    r'(?:(?:the|a)\s+)?(?P<fund_amount>' + _MONEY.pattern + r'\s+)?'
    r'(?:(?:settlement|compensation|distribution|restitution|claims?)\s+){0,2}fund\b', re.I)
_HE_CLOSURE = re.compile(
    r'\b(?:סוגר[תים]*|סגר[הו]?|סגירת|לסגור) (?:את )?ה?קרן\b|'
    r'\bה?קרן\b[^.;\n]{0,100}?\bנסגר(?:ה|ת)\b')
_SETTLEMENT = re.compile(r'\b[מהבלכש]{0,2}(?:הסדר|פשרה)\b')
_REPAIR = ('Preserve the closure or order to close an existing fund as stated. Preserve the fund amount, parties and '
           'settlement as its origin (קרן שהוקמה במסגרת הסדר). Do not announce a new '
           'settlement, fine, award or fund. Keep payments and balances separate. '
           'Do not add dates or facts missing from the source.')


def _usd(text):
    for amount in _MONEY.finditer(text):
        if amount['usd'] or amount['unit']:
            value = Decimal(amount['value'].replace(',', '') + (amount['fraction'] or ''))
            return value * _SCALE.get((amount['scale'] or '').lower(), 1)
    return None


def legal_feedback(title, text):
    if not re.search(r'\bsettlement\b', title, re.I):
        return None
    event = _CLOSURE.search(title)
    if not event or re.search(r"\b(?:not|never|if|unless)\s+(?:\w+\s+){0,3}$", title[:event.start()], re.I):
        return None
    shown = ' '.join(CONTROLS.sub('', text).split())
    closure = _HE_CLOSURE.search(shown)
    if not closure or not _SETTLEMENT.search(shown):
        return _REPAIR
    # A remaining balance or earlier distribution elsewhere cannot substantiate
    # a different amount attached to the fund.
    expected = _usd(event['fund_amount'] or '')
    if expected is not None:
        fund = shown[shown.index('קרן', closure.start()) + len('קרן'):]
        clause = re.split(r'[;:!?]|[.,](?!\d)|\b(?:יתרה|יתרת|נותר[הו]?|חולק[הו]?|קנס)\b', fund)[0]
        if _usd(clause) != expected:
            return _REPAIR
    return None
