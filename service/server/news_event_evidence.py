"""Recognize source facts whose context can affect an editorial decision."""
import re
from typing import NamedTuple


class EventFact(NamedTuple):
    kind: str
    status: str
    passage: str


_QUARTER = r'(?:Q[1-4]|[1-4]Q|(?:first|second|third|fourth)[- ]quarter)'
_MONTHS = (
    'jan feb mar apr may jun jul aug sep oct nov dec',
    'january february march april may june july august september october november december',
)
_MONTH = '|'.join(name for group in reversed(_MONTHS) for name in group.split())
_EARNINGS_LABEL = re.compile(
    rf'\b{_QUARTER}(?:\s+(?:FY\s*)?20\d{{2}})?\s+(?:financial\s+)?'
    r'(?:earnings(?:\s+results)?|results)\s*:?\s*$', re.I)
_MONTHLY_SALES_LABEL = re.compile(rf'\b(?P<month>{_MONTH})\.?\s+(?:net\s+)?sales results\s*:?\s*$', re.I)
_NOT_A_RELEASE = re.compile(
    r'\b(?:preview|transcript|to announce|will report|expected to|forecast|'
    r'prior|previous|fake|denies|denied|hypothetical|repost)\b', re.I)
_BRIEF_METRIC = re.compile(
    r'^\s*(?:(?:adj\.?|adjusted|reported|non-GAAP|GAAP)\s+)?'
    r'(?P<metric>EPS|earnings per share|revenue|rev\.?|net sales|sales)\s*:?\s*'
    r'(?:US)?[$€£]\s*[−+-]?\d+(?:,\d{3})*(?:\.\d+)?'
    r'(?:\s*(?:bn|mn|[BM]\b|million|billion))?', re.I)
_METRIC_PREVIEW = re.compile(r'^\s*(?:previous|prior|consensus|forecast|expect(?:ed|ations?)|est\.?)\b', re.I)
_SALES_VALUE = re.compile(
    r'^(?:net\s+)?sales\s*:\s*(?:US)?[$€£]\s*\d[\d,.]*'
    r'\s*(?:bn|mn|[BM]\b|million|billion)\s*,?\s*[−+-]?\d+(?:\.\d+)?%\s*'
    r'(?:Y/Y|YoY|year[- ]over[- ]year)\b', re.I)
_FORMAL_BUDGET = re.compile(
    r'\b(?:President(?:\s+[A-Z][a-z]+)?|White House|administration)\s+'
    r'(?:asked|asks|urged|urges|formally requested|formally requests|submitted|submits)\s+'
    r'Congress\b.{0,130}(?:[$€£]\s*\d[\d,.]*\s+(?:million|billion|trillion)|'
    r'\b(?:federal budget|funding request)\b)', re.I)
_BUDGET_TERMS = re.compile(r'\b(?:federal budget|funding request|military funding|discretionary spending)\b', re.I)
_REGULATOR = r'(?:DOJ|FTC|SEC|Department of Justice|Securities and Exchange Commission|Senate(?:\s+[\w-]+){0,3})'
_FORMAL_PROBE = re.compile(
    rf'\b(?:probed|investigated|subpoenaed)\s+by\s+(?:the\s+)?(?:key\s+)?{_REGULATOR}\b'
    rf'|\b{_REGULATOR}\b.{{0,35}}\b(?:opens?|opened|launches?|launched)\s+(?:an?\s+)?'
    r'(?:formal\s+)?(?:probe|investigation)\s+into\b'
    rf'|\b{_REGULATOR}\b.{{0,28}}\b(?:issued a subpoena|subpoenaed)\b', re.I)
_PROBE_HEDGE = re.compile(
    r'\b(?:not|no|denied|denies|considers?|weighs?|could|might|may|'
    r'calls? for|requested|asks? for|hypothetical|would)\b', re.I)


def _source_lines(excerpt):
    return [line.strip() for line in re.split(r'[\n;•]+', excerpt) if line.strip()]


def reported_figures(title, excerpt):
    """Actual labeled values, including terse releases with a separate heading."""
    if _NOT_A_RELEASE.search(title) or '?' in title:
        return None
    lines = _source_lines(excerpt)
    if _EARNINGS_LABEL.search(title):
        metrics = {}
        for line in lines:
            if match := _BRIEF_METRIC.match(line):
                tail = line[match.end():]
                # "EPS $X expected" is a preview. A separate comparison may
                # follow a comma or an explicit "vs" after the actual amount.
                if _METRIC_PREVIEW.match(tail.strip()) or re.search(r'\b(?:projected|expected)\s*$', tail, re.I):
                    continue
                key = 'per_share' if match['metric'].lower() in {'eps', 'earnings per share'} else 'revenue'
                metrics.setdefault(key, line)
        if len(metrics) == 2:
            return EventFact('compact_earnings_release', 'actual_results', metrics['per_share'])
    if match := _MONTHLY_SALES_LABEL.search(title):
        month = match['month'].lower()[:3]
        for line in lines:
            period = re.match(rf'^(?P<month>{_MONTH})\.?\s+', line, re.I)
            if (period and period['month'].lower()[:3] == month
                    and _SALES_VALUE.search(line[period.end():])):
                return EventFact('published_monthly_sales', 'actual_results', line)
    return None


def formal_public_development(title, excerpt, *, allow_budget=False, subject=None):
    """Find an explicit procedure while keeping its status separate from its impact."""
    if allow_budget and not _NOT_A_RELEASE.search(title):
        for part in (title, *_source_lines(excerpt)):
            if (match := _FORMAL_BUDGET.search(part)) and (terms := _BUDGET_TERMS.search(part, match.start())):
                if not _PROBE_HEDGE.search(part[:terms.end()]):
                    return EventFact('formal_budget_request', 'proposal', part[:terms.end()].strip())
    if subject and '?' not in title and not _PROBE_HEDGE.search(title):
        if (match := _FORMAL_PROBE.search(title)) and subject(title):
            # In the passive form, the target must be in the probed clause.
            # Names or symbols in a later comparison are not sufficient.
            lead = title[:match.start()].strip()
            target = title[match.end():].split(';', 1)[0].strip()
            if subject(lead if re.match(r'(?:probed|investigated|subpoenaed)', match[0], re.I) else target):
                return EventFact('reported_formal_inquiry', 'reported_formal_action', title)
    return None
