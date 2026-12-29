"""Headline-only share agreements. A possessive names context, not ownership."""
import re
from typing import NamedTuple

from news_analyst_routing import CONTROLS


class ShareRoles(NamedTuple):
    context: str
    buyer: str
    seller: str
    quantity: str


_NAME = r"[A-Z][A-Za-z0-9.-]*(?: (?:[A-Z][A-Za-z0-9.-]*|&|of)){0,7}"
_AGREEMENT = re.compile(
    rf"(?P<context>{_NAME})['’]s (?P<buyer>{_NAME}) "
    r"(?i:agrees? to (?:buy|purchase|acquire)) "
    r"(?P<count>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"(?i: (?:(?P<scale>thousand|million|billion) )?shares from) "
    rf"(?P<seller>{_NAME})")
_SCALES = {'thousand': 'אלף', 'million': 'מיליון', 'billion': 'מיליארד'}


def share_roles(title):
    if not title or 'shares' not in title.lower():
        return None
    source = ' '.join(CONTROLS.sub('', title).split()).removesuffix('.')
    match = _AGREEMENT.fullmatch(source)
    if not match:
        return None
    parties = tuple(match[key] for key in ('context', 'buyer', 'seller'))
    if len(set(name.casefold() for name in parties)) != 3:
        return None
    quantity = match['count']
    if match['scale']:
        quantity += ' ' + _SCALES[match['scale'].lower()]
    return ShareRoles(*parties, quantity)


def share_copy(title, excerpt):
    # Additional evidence (including filing terms) requires normal editorial review.
    roles = share_roles(title)
    if not roles or (excerpt.strip() and excerpt.split() != title.split()):
        return None
    return (f'לפי הדיווח על {roles.context}, {roles.buyer} הסכימה לרכוש '
            f'{roles.quantity} מניות מ־{roles.seller}')


def share_feedback(title, excerpt, text):
    expected = share_copy(title, excerpt)
    if not expected:
        return None
    from telegram_topics import _STOCK_IMPACT_LABELS

    # Retained stock notices wrap the same title in a symbol and impact label.
    shown = CONTROLS.sub('', text).strip().removeprefix('📰').strip()
    shown = re.sub(r'^[A-Z][A-Z0-9.-]{0,11}(?:, ?[A-Z][A-Z0-9.-]{0,11})* · ', '', shown)
    headline, _, tail = shown.partition('\n')
    if headline != expected or (tail.strip() and tail.strip() not in _STOCK_IMPACT_LABELS.values()):
        return ('Preserve the agreement, buyer, seller and share count. Do not infer ownership, '
                'the security issuer, a completed trade or new issuance from a possessive.')
    return None
