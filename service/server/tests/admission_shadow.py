"""Offline only. No queue, model, network or live dispatch adapter.

Run in service/server with python -m pytest -q -s tests/test_admission_shadow.py.
Inputs are already screened for upstream eligibility. Decisions describe the
admission step only, not delivery, editorial truth, freshness or uniqueness.
"""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import json
import re

from news_macro_routing import _COUNTRY
from news_publication_gate import decide


@dataclass(frozen=True)
class Sample:
    key: str
    provenance: str
    title: str
    excerpt: str = ''
    topic: str = 'market_news'
    watched: tuple = ()
    provider: str = 'telegram_channels'
    observed_reason: str = ''
    # Only an explicit source-side product tag may qualify the subject.
    product: str = ''
    published: str = ''
    original_publisher: str = ''
    source_kind: str = ''
    url: str = ''


_NUM = r'[+-]?\d+(?:\.\d+)?'
_SERIES = (r'(?:(?:house|home|residential property) price(?:s| index)|case[ -]?shiller(?: \d+)?|'
           r'redbook|retail sales|consumer prices?|producer prices?|CPI|PPI|industrial production)'
           r' (?:YOY|MOM|QOQ)')
_AUCTION = r'[1-9]\d?[ -](?:year|month|week) (?:high yield|bid[ -]to[ -]cover)'
_RELEASE = re.compile(
    rf'(?P<country>{_COUNTRY}) (?P<metric>{_SERIES}|{_AUCTION}) ACTUAL '
    rf'(?P<actual>{_NUM})(?P<unit>%?) \((?:forecast|est\.?) *(?P<estimate>{_NUM}(?P=unit)|[-–—])?, '
    rf'(?:previous|prev\.?) (?P<previous>{_NUM})(?P=unit)\)(?: \$MACRO)?(?:\|FJ)?', re.I)
_COMPETITION = re.compile(
    r"(?P<subject>.+?) customers (?:are )?"
    r"(?P<action>increasingly willing to discuss|considering|evaluating|testing) "
    r"(?P<alternatives>.+?) as (?:alternatives|an alternative) (?:-|–|—) (?:source|sources)\.?"
    r"(?P<tags>(?: \$[A-Z][A-Z0-9.-]{0,9})*)(?:\|FJ)?", re.I)


def _macro(match):
    label = match['metric'].lower()
    ratio = label.endswith('cover')
    if ratio == bool(match['unit']):
        return 'unit_mismatch'
    values = [Decimal(match[k].rstrip('%')) for k in ('actual', 'previous', 'estimate')
              if match[k] and match[k] not in ('-', '–', '—')]
    if ratio and any(v <= 0 for v in values):
        return 'invalid_ratio'
    if len(set(values)) == 1:
        return 'no_measured_change'
    return 'auction_result' if ratio or label.endswith('yield') else 'measured_release'


def release_fields(release):
    reason = _macro(release)
    if reason not in {'measured_release', 'auction_result'}:
        return reason, None
    fields = release.groupdict()
    estimate = fields['estimate']
    fields['estimate'] = (None if estimate in (None, '-', '–', '—', '')
                          else estimate.removesuffix('%'))
    return reason, fields


def _competitive(match, watched, product):
    # Names must be separately supplied by the fixture, never deduced from
    # appended ticker tags. Require all parties to map unambiguously.
    subject = match['subject'].casefold()
    if product:
        subject = subject.removesuffix(' ' + product.casefold())
    names = [subject, *re.split(r', | and ', match['alternatives'], flags=re.I)]
    symbols = set()
    for name in names:
        matches = {ticker for ticker, company in watched if company.casefold() == name.casefold()}
        if len(matches) != 1 or symbols & matches:
            return 'unverified_parties'
        symbols.update(matches)
    if not {tag[1:].upper() for tag in match['tags'].split()} <= symbols:
        return 'conflicting_symbol'
    return 'attributed_competitive_interest'


def compare(sample):
    row = dict(provider=sample.provider, title=sample.title,
               source_facts_json=json.dumps({'source_excerpt': sample.excerpt}))
    if sample.published:
        row['published_at'] = sample.published
    base = decide(row, sample.topic, watched=sample.watched)
    baseline = base.disposition in ('direct', 'digest')
    result = dict(key=sample.key, baseline=baseline, baseline_reason=base.reason,
                  disposition=base.disposition, candidate=baseline, reason=base.reason,
                  observed_reason=sample.observed_reason)
    if sample.observed_reason and base.reason != sample.observed_reason:
        result['reason'] = 'baseline_drift'
        return result
    if (base.disposition != 'review' or sample.provider != 'telegram_channels'
            or base.reason not in ('material_change_not_established', 'watchlist_material_fact_missing')):
        return result
    title = ' '.join(sample.title.split())
    if len(title) > 360 or ' '.join(sample.excerpt.split()) not in ('', title):
        reason = 'requires_context_review'
    elif sample.topic == 'market_news' and (release := _RELEASE.fullmatch(title)):
        reason, fields = release_fields(release)
        if fields:
            result['evidence'] = fields
    elif sample.topic == 'watchlist_news' and (event := _COMPETITION.fullmatch(title)):
        reason = _competitive(event, sample.watched, sample.product)
        if reason == 'attributed_competitive_interest':
            result['evidence'] = event.groupdict()
    else:
        reason = 'insufficient_structured_evidence'
    result.update(reason=reason, candidate=reason in {
        'measured_release', 'auction_result', 'attributed_competitive_interest'})
    return result


def replay(samples, labels=None):
    """Supply independent labels by key only after computing both decisions."""
    reports = {}
    seen = set()
    for sample in samples:
        if sample.provenance not in ('observed', 'fixture') or sample.key in seen:
            raise ValueError('invalid provenance or repeated sample key')
        seen.add(sample.key)
        decision = compare(sample)
        reports.setdefault(sample.provenance, []).append(decision)
    for key, rows in reports.items():
        stats = dict(rows=len(rows), baseline=sum(r['baseline'] for r in rows),
                     candidate=sum(r['candidate'] for r in rows),
                     additions=sum(r['candidate'] and not r['baseline'] for r in rows),
                     baseline_reasons=dict(Counter(r['baseline_reason'] for r in rows)),
                     candidate_reasons=dict(Counter(r['reason'] for r in rows)),
                     reason_drift=sum(bool(r['observed_reason']) and r['observed_reason'] != r['baseline_reason']
                                      for r in rows))
        if labels is not None:
            for lane in ('baseline', 'candidate'):
                stats[lane + '_label_counts'] = dict(Counter(
                    ('tp' if r[lane] else 'fn') if labels[r['key']] else ('fp' if r[lane] else 'tn')
                    for r in rows if type(labels.get(r['key'])) is bool))
        reports[key] = stats
    return reports
