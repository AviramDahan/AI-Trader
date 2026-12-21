"""Preserve the parties to a joint takeover bid, never infer them from its ticker."""
import re
from typing import NamedTuple

from news_analyst_routing import CONTROLS


_TARGET = r'Imperial Brands(?: plc)?'
_BIDDERS = r'Altria(?: Group)?(?:, | and | & )Japan Tobacco(?: Inc\.?)?'
_OWNER = rf"{_BIDDERS}(?:['’]s)?"
_ROUND = {'first': 'הראשונה', 'second': 'השנייה', 'third': 'השלישית', 'latest': 'האחרונה'}
_CURRENCY = {'$': 'דולר', '£': 'ליש״ט', '€': 'אירו'}
_PRICE = r'(?P<currency>[$£€]) *(?P<amount>[0-9]{1,3}(?:\.[0-9]{1,4})?) *(?:billion|bn|b)'
_TERMS = rf'(?:(?:a|the) )?(?:(?P<stage>{"|".join(_ROUND)}) )?(?:{_PRICE} )?'
_OFFER = r'(?:takeover|buyout|acquisition) (?:bid|offer|proposal)'
_REJECTS = r'(?:rejects|(?:has )?rejected)'
_REJECTED = r'(?:(?:is|was|has been) )?rejected'
# Require one full declarative clause. Never upgrade a rumour or a preview,
# or turn a rejected proposal followed by new terms into a blanket rejection.
_EXPLICIT = tuple(re.compile(pattern, re.I | re.ASCII) for pattern in (
    rf'{_TARGET} {_REJECTS} {_TERMS}{_OFFER} (?:from|by) {_BIDDERS}',
    rf'{_TARGET} {_REJECTS} {_OWNER} {_TERMS}{_OFFER}',
    rf'{_OWNER} (?:have )?{_TERMS}{_OFFER} {_REJECTED} by {_TARGET}',
    rf'{_TERMS}{_OFFER} (?:from|by) {_BIDDERS} {_REJECTED} by {_TARGET}',
))
# "For X" establishes the target. Unlike "by X", it does not name the rejector.
_PASSIVE = re.compile(
    rf'{_OWNER} (?:have )?{_TERMS}(?:{_OFFER}|bid|offer) for {_TARGET} {_REJECTED}', re.I | re.ASCII)
# The source may identify only a consortium. Do not supply its other
# members from an earlier article or from knowledge of this transaction.
_CONSORTIUM = re.compile(
    rf'{_TARGET} {_REJECTS} {_TERMS}takeover approach from Altria Consortium', re.I | re.ASCII)
_REVERSED = re.compile(
    r"(?:אלטריה|Altria)(?: ו[-־]?|, | and | & )(?:טבא?קו יפן|יפן טבק|ג[׳']?פן טבא?קו|Japan Tobacco) "
    r'דחו את הצעת ה?רכישה (?:של|מאת) (?:אימפריאל ברנדס|Imperial Brands)\b',
    re.I)


class Rejection(NamedTuple):
    named_rejector: bool
    stage: str
    currency: str
    amount: str
    consortium: bool

    def hebrew(self):
        stage = ' ' + _ROUND[self.stage] if self.stage else ''
        price = f' בסך {self.amount} מיליארד {_CURRENCY[self.currency]}' if self.amount else ''
        if self.consortium:
            return f'אימפריאל ברנדס דחתה את הפנייה{stage} של קונסורציום אלטריה לרכישתה{price}'
        bidders = 'אלטריה וג׳פן טבאקו'
        if self.named_rejector:
            return f'אימפריאל ברנדס דחתה את הצעת הרכישה{stage} של {bidders}{price}'
        return f'נדחתה ההצעה{stage} של {bidders} לרכישת אימפריאל ברנדס{price}'


def _parse(title):
    if not title or 'imperial' not in title.lower():
        return None
    title = ' '.join(title.split()).removesuffix('.')
    for pattern in (*_EXPLICIT, _PASSIVE, _CONSORTIUM):
        if match := pattern.fullmatch(title):
            return Rejection(pattern is not _PASSIVE, (match['stage'] or '').lower(),
                             match['currency'] or '', match['amount'] or '', pattern is _CONSORTIUM)
    return None


def standalone_rejection(facts):
    title = facts['title']
    parsed = _parse(title)
    if not parsed:
        return None
    excerpt = facts.get('source_excerpt') or ''
    if len(excerpt) >= 2000 or (excerpt.strip() and ' '.join(excerpt.split()) != ' '.join(title.split())):
        return None  # Additional evidence still goes through full editorial review.
    return parsed


def currency_identity(title):
    # Preserve the existing dollar key; distinguish a currency-only change.
    if (offer := _parse(title)) and offer.currency in ('£', '€'):
        return title.replace(offer.currency, 'GBP ' if offer.currency == '£' else 'EUR ')
    return title


def reversed_roles(title, text):
    # Also catch known bad copy on cached and already queued notices.
    return bool(_parse(title) and _REVERSED.search(' '.join(CONTROLS.sub('', text).split())))
