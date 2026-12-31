"""Test-only decision comparison. No storage, model, clock or delivery access."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from news_event_timing import _MONTHS
from hashlib import sha256
from itertools import islice
import json
import re

from shadow_context import context_evidence, filing_evidence
from admission_shadow import Sample, compare, release_fields, _RELEASE
from news_commodity_units import _SETTLEMENT, _CONTRACTS, _NAMES
from news_auction_wire import auction_copy, _RESULT
from news_fed_survey import survey_print
from news_public_facts import national_trade_copy, _TRADE_FIELDS
from news_macro_identity import _REGION
from news_macro_routing import _NATIONAL_TRADE, _PREFIX

MAX_BATCH = 512
MAX_RECHECKS = 64


@dataclass(frozen=True)
class Input:
    sample: Sample
    received: str
    # Optional upstream verified event time, not the article's update time.
    event_at: str = ''
    # Common external release identifier, including round/period, not a gold label.
    release: str = ''
    # Optional verified event provenance supplied independently of publisher text.
    # Never populated from a headline, domain, relevance label or model prediction.
    verified_origin: str = ''


def instant(value):
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (AttributeError, ValueError, TypeError, OverflowError):
        return None


def settlement_match(title):
    """Dated exchange settlement, not an intraday quote or forecast.

    Only nominate complete delivery-month closes. No inferred year, change,
    market direction or calendar spread. Preserve original lines as evidence.
    """
    parts = title.split()
    months = {name.lower() for name in _MONTHS}
    for i, part in enumerate(parts):
        if part.lower() in months:
            parts[i] = part[:3]
    normalized = ' '.join(parts)
    m = _SETTLEMENT.fullmatch(normalized)
    return m


def settlement_fields(title, *, identity_only=False):
    m = settlement_match(title)
    if not m or (not identity_only and (not m[3] or m[6])):
        return None
    venue, name, month, price, unit = m.groups()[:5]
    value = Decimal(price.replace(',', ''))
    if value <= 0:
        return None
    # Contract units must agree. The existing generic parser accepts any
    # quotation unit, including perfectly valid units for a different asset.
    expected = {'wti crude':'barrel','wti crude oil':'barrel','crude oil':'barrel','brent crude':'barrel',
                'gasoline':'gallon','diesel':'gallon','natural gas':'mmbtu','nat gas':'mmbtu',
                'gold':'troy ounce','silver':'troy ounce','copper':'pound'}.get(name.lower())
    if not expected or _NAMES[unit.lower()] != _NAMES[expected]:
        return None
    return dict(venue=venue.lower(), instrument=_CONTRACTS[name.lower()],
                month=(month or '').lower(), price=price, unit=expected,
                direction=(m[6] or '').lower(), change=m[7], percent=m[8])


def additional_print(title):
    """Second pass reuses complete official wire parsers, never routing alone."""
    from news_inventory_print import inventory_print, narrative_inventory
    if observation := narrative_inventory(title):
        return 'reported_inventory', observation
    if parsed := inventory_print(title):
        series, fields = parsed
        return 'inventory_change', dict(series=series, **{k: str(v[0]) for k, v in fields.items()})
    if settlement := settlement_fields(title):
        return 'contract_settlement', settlement
    if m := survey_print(title):
        fields = {k: m[k] for k in ('actual', 'previous', 'forecast')}
        values = {Decimal(v) for v in fields.values() if v and v not in '-–—'}
        if len(values) > 1:
            return 'survey_result', dict(fields, series=m['series'] or m['empire'],
                                         district=m['district'] or m['bank'], month=m['month'])
    if (match := _RESULT.fullmatch(title)) and auction_copy(dict(title=title, source_excerpt='')):
        term, unit, issue, metric, actual, forecast, prior, size, scale, day = match.groups()
        values = [Decimal(v.rstrip('%')) for v in (actual, forecast, prior) if v != '-']
        if (prior != '-' and len(set(values)) > 1
                and (metric.lower() == 'high yield' or min(values) > 0)):
            return 'sovereign_auction', dict(term=term, unit=unit, issue=issue, metric=metric,
                actual=actual, forecast=forecast, previous=prior, amount=size, scale=scale, date=day)
    if national_trade_copy(dict(title=title, provider='telegram_channels', scope='market')):
        clean = _PREFIX.sub('', title)
        subject = _NATIONAL_TRADE.match(clean)
        fields = _TRADE_FIELDS.fullmatch(clean[subject.end():]) if subject else None
        if fields:
            values = [v for v in (fields['actual'], fields['forecast'], fields['previous']) if v]
            # Do not compare magnitudes with different currencies or scales.
            units = {re.sub(r'[\d.,+\-−\s]', '', v).upper() for v in values}
            numbers = {Decimal(re.sub(r'[^\d.+-]', '', v.replace('−', '-'))) for v in values}
            if len(units) == 1 and len(numbers) > 1:
                return 'trade_result', dict(subject=subject[0], **fields.groupdict())
    return None


def evaluate(samples, *, budget=MAX_RECHECKS):
    """Frozen headline-only evaluation. No timestamp or eligibility inferred."""
    if type(budget) is not int or not 0 <= budget <= MAX_RECHECKS:
        raise ValueError('invalid second-pass budget')
    rows = list(islice(samples, MAX_BATCH + 1))
    if len(rows) > MAX_BATCH or len({s.key for s in rows}) != len(rows):
        raise ValueError('oversize batch or duplicate key')
    from shadow_release_evidence import pmi_print
    decisions = {}
    for s in rows:
        if len(s.title) > 600 or len(s.excerpt) > 2000:
            raise ValueError('oversize source')
        result = compare(s)
        decisions[s.key] = result
        from news_inventory_print import invalid_inventory_context
        published = instant(s.published)
        if s.topic == 'market_news' and invalid_inventory_context(s.title, published.date() if published else None):
            result.update(candidate=False, reason='invalid_inventory_context')
            continue
        if (result['reason']=='insufficient_structured_evidence' and s.topic=='market_news'
                and s.provider=='telegram_channels' and not s.watched and budget
                and (pmi := pmi_print(' '.join(s.title.split())))):
            budget -= 1
            result.update(candidate=True, reason='survey_print', second_pass='pmi',
                          evidence=dict(assertion=s.title,fields=tuple(str(x) if x is not None else None for x in pmi[2])))
            continue
        if (result['reason'] in ('material_change_not_established','insufficient_structured_evidence')
                and result['baseline_reason']=='material_change_not_established' and result['disposition']=='review'
                and not result['candidate'] and budget):
            from shadow_rss_evidence import rss_evidence
            if event := rss_evidence(s, published):
                budget -= 1
                result.update(candidate=True, reason=event[0], evidence=event[1], second_pass='rss')
                continue
        if (result['reason']=='unconfirmed_development' and budget and not result['candidate']
                and (filing := filing_evidence(s))):
            budget -= 1
            result.update(candidate=True, reason='reported_lawsuit', evidence=filing, second_pass='filing')
            continue
        if (result['reason'] in ('requires_context_review','insufficient_structured_evidence')
                and result['baseline_reason']=='material_change_not_established'
                and result['disposition']=='review' and not result['candidate'] and budget
                and (event := context_evidence(s))):
            budget -= 1
            result.update(candidate=True, reason=event[0], evidence=event[1], second_pass='context')
            continue
        if (result['reason'] != 'insufficient_structured_evidence' or s.topic != 'market_news'
                or result['disposition'] != 'review' or s.provider != 'telegram_channels'
                or result['candidate'] or len(s.title) > 360):
            continue
        if not budget:
            result['second_pass'] = 'budget_exhausted'
            continue
        budget -= 1
        title = ' '.join(s.title.split())
        proof = additional_print(title)
        result['second_pass'] = 'confirmed' if proof else 'insufficient'
        if proof:
            result.update(candidate=True, reason=proof[0], evidence=proof[1])
    from shadow_editorial import apply_policy
    for s in rows:
        apply_policy(s,decisions[s.key])
    return decisions


def identity(item, result):
    """Group equivalent observations only. Distinct numbers remain updates."""
    s = item.sample
    title = ' '.join(s.title.split())
    excerpt = ' '.join(s.excerpt.split())
    # Without a verified common release ID, collapse only identical text
    # and source publication time, not two different periods or events.
    kind, proof = result['reason'], result.get('evidence')
    # A baseline direct decision bypasses the review parser. Extract only for
    # comparison, after admission, so equivalent sources use the same key.
    if item.release and not proof and s.topic == 'market_news' and excerpt in ('', title):
        if release := _RELEASE.fullmatch(title):
            kind, proof = release_fields(release)
        elif metadata := additional_print(title):
            kind, proof = metadata
    # Direct and reviewed observations use the same canonical event tuple.
    context = context_evidence(s) if s.topic == 'market_news' else None
    if result.get('second_pass') in ('filing','rss'):
        context = (kind, proof)
    if context:
        kind, proof = context
        # Identity retains material action, amounts and attribution. No claim
        # of equivalence across days or different supplied rounds.
        anchor = item.release or instant(s.published).date().isoformat()
        if kind == 'official_minutes':
            # The issuer and full meeting interval are already explicit.
            anchor = item.release
        body = ('context', anchor, kind,
                proof.get('identity') or proof['assertion'].casefold())
    elif item.release and proof and kind in {
            'measured_release', 'auction_result', 'survey_result', 'sovereign_auction', 'trade_result'}:
        fields = {k: v.casefold() if isinstance(v, str) else v for k, v in proof.items()}
        if 'country' in fields:
            fields['country'] = _REGION.get(fields['country'], fields['country'])
        for key in ('actual', 'previous', 'estimate', 'forecast'):
            value = fields.get(key)
            if value and re.fullmatch(r'[+-]?\d+(?:\.\d+)?%?', value):
                number = format(Decimal(value.rstrip('%')), 'f')
                if '.' in number:
                    number = number.rstrip('0').rstrip('.')
                fields[key] = ('0' if number == '-0' else number) + ('%' if value.endswith('%') else '')
        body = ('verified', item.release, kind, fields)
    else:
        body = ('exact', item.release, title, excerpt,
                None if item.release else instant(s.published).isoformat())
    audience = (s.topic, sorted(s.watched))
    event = instant(item.event_at).isoformat() if item.event_at else ''
    return sha256(json.dumps([audience, event, body], sort_keys=True).encode()).hexdigest()


def _auction_date_consistent(item, start, published, event):
    # An explicit Treasury auction date has day precision in New York.
    # Check that date independently of the publication and receipt timestamps.
    fields = _RESULT.fullmatch(' '.join(item.sample.title.split()))
    if not fields or not fields[10]:
        return True
    try:
        day = date.fromisoformat(fields[10])
    except ValueError:
        return False
    zone = ZoneInfo('America/New_York')
    return (start.astimezone(zone).date() <= day <= published.astimezone(zone).date()
            and (event is None or event.astimezone(zone).date() == day))


def select(inputs, *, cutoff, as_of, receipts=(), budget=MAX_RECHECKS):
    """One bounded snapshot. Return proposals, never commit a receipt.

    Caller supplies the authorized validity interval and previously confirmed
    shadow receipts. Repeating the same snapshot produces stable identities.
    """
    start, end = instant(cutoff), instant(as_of)
    if not start or not end or start > end:
        raise ValueError('invalid eligibility window')
    items = list(islice(inputs, MAX_BATCH + 1))
    if len(items) > MAX_BATCH or len({i.sample.key for i in items}) != len(items):
        raise ValueError('oversize batch or duplicate key')
    accepted, reasons = [], {}
    for item in items:
        pub, got = instant(item.sample.published), instant(item.received)
        event = instant(item.event_at) if item.event_at else None
        if (not pub or not got or not start <= pub <= got <= end
                or (item.event_at and (not event or not start <= event <= pub))
                or not _auction_date_consistent(item, start, pub, event)):
            reasons[item.sample.key] = 'outside_or_unknown_window'
            continue
        accepted.append((item, pub, got))
    # Preserve evaluation/budget order. Prefer primary evidence only during
    # selection of equivalent eligible observations, never during assessment.
    # Input enumeration order and provider names never break ties.
    accepted.sort(key=lambda x: (-x[1].timestamp(), x[2], x[0].sample.key))
    decisions = evaluate((i.sample for i, _, _ in accepted), budget=budget)
    from shadow_editorial import priority
    accepted.sort(key=lambda triple:priority(triple[0]))
    chosen = {}
    previous = frozenset(receipts)
    for item, pub, got in accepted:
        key = item.sample.key
        result = decisions[key]
        if not result['candidate']:
            reasons[key] = result['reason']
            continue
        token = identity(item, result)
        if token in previous or token in chosen:
            reasons[key] = 'already_confirmed' if token in previous else 'same_evidence'
            continue
        chosen[token] = dict(key=key, delay_s=(got-pub).total_seconds(), reason=result['reason'])
        if result.get('second_pass') in ('context','filing','rss'):
            chosen[token]['assertion_evidence'] = result['evidence']
    return chosen, reasons
