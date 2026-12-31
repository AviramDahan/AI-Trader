"""Bounded, offline event proposals. No database, model, delivery or clock.

An observation bundle is NOT proof of a common event across wires. Only
external release IDs or one envelope support a firm join. Keep source lines
individually attributable and expose unresolved associations separately.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from hashlib import sha256
import json
import re

from shadow_release_evidence import pmi_print
from admission_shadow import _RELEASE, release_fields, compare
from shadow_batch import (Input, MAX_BATCH, MAX_RECHECKS, _REGION, _RESULT, additional_print,
                          instant, select, settlement_fields, settlement_match)

MAX_LINES = 8


@dataclass(frozen=True)
class Observation:
    item: Input
    index: int
    line: str
    subject: tuple
    metric: str
    values: tuple


def _number(value):
    if not value or value in ('-', '–', '—'):
        return None
    return Decimal(value.rstrip('%').replace(',', ''))


def _parse(line):
    from shadow_claims import reading
    if claims := reading(line):
        return claims
    if index := pmi_print(line):
        return index
    """Reuse source grammars. Never propagate an issuer, date or unit to another line."""
    from news_inventory_print import inventory_print, narrative_inventory
    if narrative := narrative_inventory(line):
        return ('inventory',narrative['series']), 'change', (
            narrative['delta_barrels'], None, narrative['forecast_barrels'],
            narrative['level_barrels'], narrative['reference_week'])
    if parsed := inventory_print(line):
        series, fields = parsed
        return ('inventory', series), 'change', tuple(
            fields[k][0] if k in fields else None for k in ('actual', 'prior', 'forecast'))
    if m := _RELEASE.fullmatch(line):
        kind, proof = release_fields(m)
        if not proof:
            return None
        area = m['country'].casefold()
        region = _REGION.get(area, area)
        name = m['metric'].lower()
        measure = tuple(_number(proof[k]) for k in ('actual', 'estimate', 'previous'))
        if kind == 'auction_result':
            name = re.sub('bid[ -]to[ -]cover', 'bid-to-cover', name)
            term, metric = re.split(r'\s+(?=high yield|bid-to-cover)', name)
            return ('auction', region, term.replace(' ', '-'), '', ''), metric, measure
        return ('series', region, name), 'actual', measure
    if m := _RESULT.fullmatch(line):
        if not additional_print(line):
            return None
        term, unit, kind, metric, actual, forecast, prior, size, scale, date = m.groups()
        # _RESULT is the existing domestic Treasury grammar.
        region = _REGION.get(line.split()[0].lower(), line.split()[0].lower())
        notional = _number(size) * (1000 if scale.lower() == 'bln' else 1) if size else None
        return (('auction', region, term + '-' + unit.lower(), kind.lower(), date or ''),
                metric.lower(), (_number(actual), _number(forecast), _number(prior), notional))
    if settled := settlement_fields(line, identity_only=True):
        return (('settlement', settled['venue'], settled['instrument'], settled['month']),
                'price', (_number(settled['price']), settled['unit'], settled['direction'],
                          _number(settled['change']), _number(settled['percent'])))
    return None


def _lines(sample):
    title = ' '.join(sample.title.split())
    if len(sample.excerpt) >= 2000 or len(sample.title) > 360:
        return None
    lines = [' '.join(s.split()) for s in (sample.excerpt.strip() or title).splitlines() if s.strip()]
    if len(lines)==1 and lines[0]==title and ';' in title and pmi_print(title.split(';')[0].strip()):
        lines=[part.strip() for part in title.split(';')]
        if not 1 <= len(lines) <= MAX_LINES or not all(pmi_print(p) for p in lines):
            return None
        return lines
    if not 1 <= len(lines) <= MAX_LINES or any(len(s) > 360 for s in lines):
        return None
    # A body that starts on another release might be unrelated or contradictory.
    if lines[0].removesuffix('|FJ') != title.removesuffix('|FJ'):
        return None
    return lines


def _token(key):
    return sha256(json.dumps(key, ensure_ascii=True).encode()).hexdigest()


def _equivalent_close(item, lines, decision, cutoff, as_of):
    """Opt-in measurement only. Compare equivalent unit spelling under the same gate."""
    s = item.sample
    if (s.provider != 'telegram_channels' or len(lines) != 1 or decision['reason'] != 'price_or_market_recap'
            or decision['disposition'] != 'hold' or s.product or '/' not in lines[0]):
        return False
    line = lines[0]
    proof = settlement_fields(line)
    expanded = line.replace('/', ' per ')
    if not proof or settlement_fields(expanded) != proof:
        return False
    equivalent = replace(item, sample=replace(s, title=expanded, excerpt='', observed_reason=''))
    return bool(select([equivalent], cutoff=cutoff, as_of=as_of)[0])


def proposals(inputs, *, cutoff, as_of, receipts=(), budget=MAX_RECHECKS, compare_unit_forms=False, source_profile=False):
    """Snapshot only. Acknowledgements are supplied by the offline harness.

    Opaque proposals preserve the previous single-story path. For structured
    proposals the stable token indexes the event, not its mutable measurements.
    Revisions after confirmation require review, never an automatic second post.
    """
    from shadow_editorial import priority
    from itertools import islice
    rows = list(islice(inputs, MAX_BATCH + 1))
    held = {}
    if source_profile:
        from shadow_source_profile import filter_snapshot
        rows, held = filter_snapshot(rows)
    old, reasons = select(rows, cutoff=cutoff, as_of=as_of, budget=budget)
    prior = frozenset(receipts)
    chosen = {v['key']: k for k, v in old.items()}
    groups = defaultdict(list)
    remaining = budget
    for item in sorted(rows, key=lambda x: (x.received, x.sample.key)):
        s = item.sample
        if s.topic != 'market_news' or s.watched or reasons.get(s.key) in ('outside_or_unknown_window', 'invalid_inventory_context'):
            continue
        if reasons.get(s.key,'').startswith('editorial_'):
            continue
        lines = _lines(s)
        title = ' '.join(s.title.split())
        if not _parse(title) and not (';' in title and pmi_print(title.split(';')[0].strip())):
            if settlement_match(title):
                if s.key in chosen:
                    old.pop(chosen[s.key])
                reasons[s.key] = 'invalid_settlement_terms'
            continue
        if not lines:
            if s.key in chosen:
                old.pop(chosen[s.key])
            reasons[s.key] = 'unverified_envelope'
            continue
        decision = compare(s)
        if compare_unit_forms and remaining and _equivalent_close(item, lines, decision, cutoff, as_of):
            remaining -= 1
            anchor = ('release', item.release) if item.release else ('window', instant(cutoff).isoformat())
            fact = Observation(item, 0, lines[0], *_parse(lines[0]))
            groups[(anchor, fact.subject)].append(fact)
            reasons.pop(s.key, None)
            continue
        if decision['reason'] == 'baseline_drift' or decision['disposition'] not in ('review', 'direct', 'digest'):
            if s.key in chosen:
                old.pop(chosen[s.key])
            reasons[s.key] = decision['reason']
            continue
        if s.key not in chosen and (s.provider != 'telegram_channels'
                or decision['baseline_reason'] != 'material_change_not_established'):
            continue
        if s.key in chosen:
            old.pop(chosen[s.key])
        facts = []
        for index, line in enumerate(lines):
            if not remaining:
                break
            remaining -= 1
            fields = _parse(line)
            if not fields:
                break
            child = replace(item, sample=replace(s, title=line, excerpt='', observed_reason=''))
            # Preserve publication, date, source, gate and unit checks per line.
            accepted, _ = select([child], cutoff=cutoff, as_of=as_of)
            if not accepted:
                break
            facts.append(Observation(item, index, line, *fields))
        if len(facts) != len(lines):
            reasons[s.key] = 'incomplete_or_unverified_bundle'
            continue
        reasons.pop(s.key, None)
        for fact in facts:
            # A weekly series has one release per Eastern publication day.
            # This is a comparison key, never an inferred reference week.
            if fact.subject[0] == 'weekly_claims':
                from zoneinfo import ZoneInfo
                pub = instant(item.sample.published).astimezone(ZoneInfo('America/New_York'))
                anchor = ('claims_day', pub.date().isoformat())
            else:
                anchor = ('release', item.release) if item.release else ('window', instant(cutoff).isoformat())
            groups[(anchor, fact.subject)].append(fact)

    result = {k: v for k, v in old.items() if k not in prior}
    # Missing release metadata cannot establish an additional round.
    # An optional timestamp validates a release but never changes its identity.
    anchors = defaultdict(set)
    variants = defaultdict(set)
    for anchor, subject in groups:
        family = subject[:3] if subject[0] in ('auction','settlement') else subject
        anchors[family].add(anchor[0])
        variants[anchor, family].add(subject)
    for key, facts in groups.items():
        anchor, subject = key
        family = subject[:3] if subject[0] in ('auction','settlement') else subject
        times = {instant(f.item.event_at) for f in facts if f.item.event_at}
        ambiguous = len(anchors[family]) > 1 or len(times) > 1
        if subject[0] == 'settlement':
            from news_event_timing import _MONTHS
            months = {p[3] for p in variants[anchor, family]}
            if '' in months and len(months)>1:
                ambiguous = True
            # Match an earlier receipt with an unspecified contract month
            # in either order. Never infer the month of the undated quote.
            if prior:
                alternatives = [''] if subject[3] else [name[:3].lower() for name in _MONTHS]
                if any(_token((anchor, family+(m,))) in prior for m in alternatives):
                    ambiguous = True
        if subject[0] == 'auction':
            peers = variants[anchor, family]
            for other in peers - {subject}:
                # Same release cannot carry conflicting instrument details.
                # Without an ID, distinct explicit classes/dates remain distinct.
                if anchor[0] == 'release' or all(not x or not y or x == y
                                                 for x, y in zip(subject[3:], other[3:])):
                    ambiguous = True
        if ambiguous:
            for f in facts:
                reasons[f.item.sample.key] = 'ambiguous_release'
            continue
        token = _token(key)
        by_metric = defaultdict(list)
        for fact in facts:
            by_metric[fact.metric].append(fact)
        amounts = {f.values[3] for f in facts if f.subject[0] == 'auction' and len(f.values) == 4
                   and f.values[3] is not None}
        if subject[0] in ('pmi', 'weekly_claims'):
            # Survey estimates belong to a source. Keep a single intact
            # reading, and do not suppress a separate component on conflict.
            pool=by_metric['index']
            if all(len({f.values[i] for f in pool if f.values[i] is not None})<=1 for i in (0,1)):
                by_metric['index']=[max(pool,key=lambda f: (-priority(f.item), instant(f.item.sample.published),
                    f.values[1] is not None,f.values[2] is not None,f.item.sample.key))]
        if subject[0] == 'inventory':
            # Forecasts belong to the wire, not the observation. Select one intact
            # report, never splice the prior or forecast from another source.
            pool = by_metric['change']
            if all(len({f.values[i] for f in pool if len(f.values)>i and f.values[i] is not None}) <= 1
                   for i in (0, 1, 3, 4)):
                preferred = max(pool, key=lambda f: (-priority(f.item), instant(f.item.sample.published),
                                                   f.values[1] is not None, f.values[2] is not None,
                                                   -instant(f.item.received).timestamp(), f.item.sample.key))
                by_metric['change'] = [preferred]
        if subject[0] == 'settlement':
            # An explicit move supplements the price. Never splice terms
            # from separate lines, or prefer a newer contradictory price.
            pool = by_metric['price']
            incompatible = any(len({f.values[i] for f in pool if f.values[i] not in (None, '')}) > 1
                               for i in range(5))
            if not incompatible:
                def detail(fact):
                    return sum(v not in (None, '') for v in fact.values)
                most = max(map(detail, pool))
                by_metric['price'] = [f for f in pool if detail(f) == most]
        conflict = len(amounts) > 1 or any(len({f.values for f in pool}) > 1 for pool in by_metric.values())
        if conflict or token in prior:
            for f in facts:
                reasons[f.item.sample.key] = 'conflicting_event' if conflict else 'confirmed_or_revision'
            continue
        selected = {}
        for metric, pool in sorted(by_metric.items()):
            best = min(pool, key=lambda f: (priority(f.item),-instant(f.item.sample.published).timestamp(),
                                             instant(f.item.received), f.item.sample.key, f.index))
            selected[metric] = (best.item.sample.key, best.index, best.line)
        keys = {f.item.sample.key for f in facts}
        provisional = not facts[0].item.release and len(keys) > 1
        result[token] = dict(subject=key[-1], evidence=selected, provisional=provisional,
                             sources=sorted(keys))
        if subject[0] in ('pmi', 'weekly_claims'):
            actual,previous,forecast=by_metric['index'][0].values
            result[token].update(topic='macro_news',actual=str(actual),
                previous=str(previous) if previous is not None else None,
                forecast=str(forecast) if forecast is not None else None,
                forecast_source=selected['index'][0] if forecast is not None else None)
    return result, {**reasons, **held}
