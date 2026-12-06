"""Recognize consequential, attributed market events in the source headline."""
import re
from typing import NamedTuple


class MarketEvent(NamedTuple):
    kind: str
    status: str
    identity: tuple[str, ...] = ()


_LENDER = r'(?:IMF|International Monetary Fund|World Bank|European Stability Mechanism)'
_STAFF_AGREEMENT = re.compile(
    rf'\b(?P<lender>{_LENDER})\b[^.!?]{{0,85}}\b(?:reach(?:es|ed)?|concludes?|concluded)\s+'
    r'(?:an?\s+)?(?:staff[ -]level\s+)?agreement\s+on\s+(?P<review>(?:[^.:;!?]|(?<=\d)\.(?=\d)){4,145})', re.I)
_STAFF_LEVEL = re.compile(rf'\bstaff[ -]level\b|\b{_LENDER}\s+staff\b', re.I)
_REVIEW_SUBJECT = re.compile(
    r'\b(?P<round>(?:(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|'
    r'tenth|\d+(?:st|nd|rd|th))(?:\s+(?:and\s+)?)){1,3})reviews?\s+'
    r'(?:of|under)\s+(?P<borrower>[A-Z][\w -]{1,65}?)[\x27\u2019]s\b', re.I)
_PROGRAM_REVIEW = re.compile(
    r'\breviews?\b[^!?]{0,115}\b(?:extended fund facility|EFF|loan|financing|'
    r'credit facility|fund facility|stand[ -]by arrangement|resilience and sustainability facility)\b', re.I)
_MARITIME_AUTHORITY = re.compile(
    r'\b(?:CENTCOM|U\.?S\.? Central Command|coast guard|navy|maritime authority|'
    r'United Kingdom Maritime Trade Operations|UKMTO)\b', re.I)
_MARITIME_ACTION = re.compile(
    r'\b(?P<action>disables?|disabled|seizes?|seized|detains?|detained|'
    r'releases?|released)\b[^:;!?]{0,85}\b(?:commercial\s+)?'
    r'(?:tanker|bulk carrier|cargo ship|container ship|merchant vessel|M/[TV])\b', re.I)
_VESSEL_NAME = re.compile(r'\bM/[TV]\s+(?P<name>[A-Z][A-Za-z0-9-]*(?:\s+(?!(?i:with|near|in|after|off|at|on|by|says|reports)\b)[A-Z][A-Za-z0-9-]*){0,3})\b')
_UNVERIFIED = re.compile(
    r'\b(?:rumou?rs?|unconfirmed|alleged(?:ly)?|reportedly|might|could|consider(?:s|ing)?|'
    r'expects?|plans?|would|not|den(?:y|ies|ied)|corrects?|correction|retracts?)\b', re.I)
_ACTIONS = {
    'disables': 'disable', 'disabled': 'disable', 'seizes': 'seize', 'seized': 'seize',
    'detains': 'detain', 'detained': 'detain', 'releases': 'release', 'released': 'release',
}


def confirmed_market_event(title):
    """Match a stated milestone or maritime action, retaining conditional status."""
    if _UNVERIFIED.search(title) or '?' in title:
        return None
    if (agreement := _STAFF_AGREEMENT.search(title)) and _STAFF_LEVEL.search(title):
        if _PROGRAM_REVIEW.search(agreement['review']):
            identity = ()
            if review := _REVIEW_SUBJECT.search(agreement['review']):
                lender = agreement['lender'].casefold().replace('international monetary fund', 'imf')
                identity = (lender, review['borrower'].strip().casefold(), ' '.join(review['round'].lower().split()))
            return MarketEvent('official_financing_review_agreement', 'staff_level_agreement', identity)
    if ((action := _MARITIME_ACTION.search(title))
            and (authority := _MARITIME_AUTHORITY.search(title))
            and (authority.end() <= action.start() or re.search(
                r'[:,—–]\s*$', title[:authority.start()]))):
        if vessel := _VESSEL_NAME.search(action[0] + title[action.end():]):
            verb = action['action'].casefold()
            return MarketEvent('attributed_commercial_maritime_action', 'reported_action',
                               (_ACTIONS.get(verb, verb), vessel['name'].casefold()))
    return None
