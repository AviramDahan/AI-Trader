"""Bounded second look at retained source evidence for an undecided story."""
import re
from decimal import Decimal
from typing import NamedTuple

from news_event_evidence import _AMOUNT
from news_events.macro_rules import _RELEASE_NUMBER, _RELEASE_SUFFIX


class ReleaseComparison(NamedTuple):
    metric: str
    period: str
    actual: Decimal
    previous: Decimal
    forecast: Decimal | None


_PERIOD = r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)'
_BCF = _RELEASE_NUMBER + r'\s*B?'
_GAS = re.compile(
    r'^\s*(?:U\.?S\.?\s+)?EIA\s+(?:NATURAL GAS|NATGAS)\s+'
    r'(?:STORAGE )?CHANGE\s+(?:\(BCF\)|BCF)\s*'
    r'(?:(?P<period>(?:0?[1-9]|[12]\d|3[01])-'+_PERIOD+r')\s*:\s*|ACTUAL\s+)'
    r'(?P<actual>'+_BCF+r')\s*\((?:FORECAST|EST\.?)\s+'
    r'(?P<forecast>'+_BCF+r'|[-–—])[,;]\s+(?:PREVIOUS|PREV\.?)\s+'
    r'(?P<previous>'+_BCF+r')\)'+_RELEASE_SUFFIX, re.I)
_PMI = re.compile(
    r'^\s*(?P<region>Canada|Australia|UK|Eurozone|Germany|France|Italy|Spain|Japan)\s+'
    r'S&P Global\s+(?P<kind>Manufacturing|Services|Composite)\s+PMI\s+'
    r'(?P<period>'+_PERIOD+r')\s*:\s*(?P<actual>'+_RELEASE_NUMBER+r')\s*'
    r'\((?:(?:FORECAST|EST\.?)\s+(?P<forecast>'+_RELEASE_NUMBER+r'|[-–—]),\s+)?'
    r'(?:PREVIOUS|PREV\.?)\s+(?P<previous>'+_RELEASE_NUMBER+r')\)'+_RELEASE_SUFFIX, re.I)

_NAME = r'[A-Za-z0-9][\w’\x27&., -]{1,80}(?:\s+\([A-Z][A-Z0-9.-]{0,9}\))?'
_TENTATIVE = re.compile(
    r'\?|\b(?:may|might|could|would|will|not|never|considers?|potential|proposed|'
    r'planned|expected|reportedly|in talks|subject to|pending approval|rumou?red|if)\b', re.I)
_STAKE = re.compile(
    rf'^{_NAME}\s+(?:acquires?|acquired|completed the acquisition of)\s+'
    rf'{_NAME}[’\x27]s?\s+remaining\s+(?:(?:ownership|equity)\s+)?stake in\s+{_NAME}$', re.I)
_FUND = re.compile(
    rf'^{_NAME}\s+closes?\s+(?:its\s+)?{_AMOUNT}\s+'
    r'(?:[A-Za-z0-9-]+\s+){0,5}fund\b', re.I)
_COMMERCIAL_LAUNCH = re.compile(
    rf'^{_NAME}\s+(?:launches?|launched)\s+[^;!?]{{5,130}};\s+'
    r'first commercial (?:cases?|orders?|installations?|deployments?)\s+(?:were\s+)?'
    r'(?:completed|delivered|filled)\b', re.I)


def _value(text):
    text = (text or '').strip().upper().rstrip('B')
    return Decimal(text) if text and text not in '-–—' else None


def release_comparison(title):
    """Recognize explicit values and units without inventing a publication period."""
    if gas := _GAS.fullmatch(title):
        return ReleaseComparison('eia_natural_gas_bcf', (gas['period'] or '').lower(),
                                 _value(gas['actual']), _value(gas['previous']), _value(gas['forecast']))
    if pmi := _PMI.fullmatch(title):
        values = (_value(pmi['actual']), _value(pmi['previous']), _value(pmi['forecast']))
        if all(value is None or 0 <= value <= 100 for value in values):
            key = f"{pmi['region'].lower()}_{pmi['kind'].lower()}_pmi"
            return ReleaseComparison(key, pmi['period'].lower(), *values)
    return None


_EXECUTIVE = r'(?:CEO|chief executive(?: officer)?)'
_APPOINTMENT = re.compile(
    rf'(?P<issuer>{_NAME}) appoints (?P<person>[\w .’\x27-]{{2,58}}) as '
    rf'(?:(?:its|new|first|female|male) ){{0,3}}{_EXECUTIVE}\.?', re.I)
_BANK_OUTAGE = re.compile(
    r'(?:JUST IN: |BREAKING: )?(?:[\U0001F1E6-\U0001F1FF]{2} )?'
    r'(?:Bank of [\w -]{2,40}|[\w -]{2,40} Bank) hit by (?:repeated |a )?cyber[ -]?attacks?, '
    r'(?:temporarily )?suspends (?:online|mobile) banking(?: and mobile app transactions)?\.?', re.I)
_DOUBT = re.compile(
    r'\b(?:denies|denied|false|unconfirmed|possible|suspected|precaution|investigating|'
    r'last year|previously|correction|retracted|20\d\d)\b', re.I)


def wire_evidence(title, excerpt):
    """Rescue explicit service outages and corroborated executive changes only."""
    if _DOUBT.search(title) or _TENTATIVE.search(title):
        return None
    body = ' '.join(excerpt.removeprefix(title).split())
    if _DOUBT.search(body) or _TENTATIVE.search(body):
        return None
    if _BANK_OUTAGE.fullmatch(title):
        return 'automatic_review_bank_outage', 'reported_disruption'
    match = _APPOINTMENT.fullmatch(title)
    if not match or not body:
        return None
    report = re.match(
        rf'{re.escape(match["issuer"])}(?: International| Inc\.?| Ltd\.?)? '
        rf'(?:on (?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day )?appointed '
        rf'(?P<name>[\w’\x27-]+(?: [\w’\x27-]+){{1,4}})(?:, [^,.!?;]{{1,90}},)? '
        rf'as (?:its )?(?:new )?{_EXECUTIVE}(?=[.,]|$)', body, re.I)
    if report and match['person'].casefold() in ('company veteran', report['name'].casefold()):
        return 'automatic_review_ceo_appointment', 'reported_appointment'
    return None


def evidence(title):
    """Only explicit new developments qualify on the second pass."""
    if release_comparison(title):
        return 'automatic_review_measured_release', 'reported_measurement'
    if not _TENTATIVE.search(title):
        if _STAKE.fullmatch(title.rstrip('.')):
            return 'automatic_review_completed_stake_acquisition', 'reported_acquisition'
        if _FUND.search(title):
            return 'automatic_review_closed_fund', 'reported_close'
        if _COMMERCIAL_LAUNCH.search(title):
            return 'automatic_review_delivered_commercial_launch', 'reported_launch'
    return None
