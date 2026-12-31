"""Run: python tests/shadow_benchmark.py EXTERNAL_FOLDER (from service/server).

Use an external folder with shadow_headlines.json and shadow_labels.json.
Selected input comparison only. Do not treat specialist referrals as confirmed
sends. Group labels are for scoring, never passed to the candidate.
"""
from collections import Counter
import json
from math import ceil
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(HERE.parent))

from shadow_batch import Input, Sample, evaluate, instant, select


def _load(folder, name):
    return json.loads((folder / name).read_text(encoding='utf8'))


def _sample(r):
    return Sample(r['key'], r['source'], r['title'], topic=r['topic'],
                  provider=r['provider'], published=r.get('published', ''),
                  observed_reason=r.get('observed_reason', ''),
                  original_publisher=r.get('original_publisher') or r.get('publisher') or '',
                  source_kind=r.get('source_kind',''),url=r.get('url',''))


def predict(records):
    return evaluate(map(_sample, records))


def timed_check(rows):
    """Intake-time decision, no looking ahead. A window is not an event date.

    Use only the audited 13:14 to 20:02 inclusive (Israel, UTC+2) slice.
    This deliberately measures neither pre-window sources nor live sends.
    """
    receipts, decisions, skipped = set(), [], Counter()
    for row in sorted(rows, key=lambda r: r.get('received', '')):
        if not (row.get('published') and row.get('received')):
            skipped['timestamps_unavailable'] += 1
            continue
        start = row['day'] + 'T11:14:00Z'
        stop = row['day'] + 'T18:03:00Z'
        if not start <= row['received'] < stop:
            skipped['outside_slice'] += 1
            continue
        item = Input(_sample(row), row['received'])
        picks, _ = select([item], cutoff=start, as_of=row['received'], receipts=receipts)
        receipts.update(picks)
        decisions.append((item, start))
    # Offline acknowledgement set, not database outbox confirmations.
    again = sum(len(select([item], cutoff=start, as_of=item.received, receipts=receipts)[0])
                for item,start in decisions)
    return dict(inputs=len(decisions), proposals=len(receipts),
                replayed_proposals=again, skipped=dict(skipped))


def _score(keys, decisions, labels, lane):
    label = {k: value for value in ('yes', 'no', 'uncertain') for k in labels[value]}
    cluster = {k: group[0] for group in labels['same_event'] for k in group}
    # Collapse complementary metrics for event recall. Extra hits are NOT
    # necessarily duplicate messages: one may add a different measurement.
    eligible = {k for k in keys if label[k] != 'uncertain'
                and decisions[k]['disposition'] != 'specialist'}
    relevant = {cluster.get(k, k) for k in eligible if label[k] == 'yes'}
    positive = [k for k in eligible if decisions[k][lane]]
    hits = {cluster.get(k, k) for k in positive}
    tp = len(hits & relevant)
    return dict(tp=tp, fp=len(hits-relevant), fn=len(relevant-hits),
                recall=round(tp/len(relevant), 4) if relevant else None,
                precision=round(tp/len(hits), 4) if hits else None,
                admitted_rows=len(positive), extra_same_event_rows=len(positive)-len(hits),
                excluded=len(keys)-len(eligible))


def report(folder):
    rows = _load(folder, 'shadow_headlines.json')
    results = predict(rows)
    labels = _load(folder, 'shadow_labels.json')
    all_labels = labels['yes'] + labels['no'] + labels['uncertain']
    if sorted(all_labels) != sorted(results):
        raise ValueError('independent labels missing or overlapping')
    grouped = [key for group in labels['same_event'] for key in group]
    if len(set(grouped)) != len(grouped) or set(grouped) - set(labels['yes']):
        raise ValueError('invalid event group')
    observed = [r['key'] for r in rows if r['source'] == 'observed']
    daily = {}
    latency = {}
    for r in rows:
        day, result = r['day'], results[r['key']]
        daily.setdefault(day, Counter()).update(rows=1, baseline=int(result['baseline']),
                                                candidate=int(result['candidate']),
                                                specialist=int(result['disposition'] == 'specialist'))
        if r.get('published') and r.get('received'):
            delay = (instant(r['received']) - instant(r['published'])).total_seconds()
            latency.setdefault(r['provider'], []).append(delay)
    return dict(days=daily, timed_check=timed_check(rows), source=Counter(r['source'] for r in rows),
                observed_reason_drift=[k for k,v in results.items() if v['reason']=='baseline_drift'],
                paired_input_delay_seconds={p:dict(n=len(t),median=median(t),p95=sorted(t)[ceil(len(t)*.95)-1])
                                            for p,t in latency.items()},
                new_by_reason=Counter(x['reason'] for x in results.values() if x['candidate'] and not x['baseline']),
                **{name:{lane:_score(keys, results, labels, lane) for lane in ('baseline','candidate')}
                   for name, keys in [('selected',results), ('observed_only',observed),
                                      ('excluding_wire_fixtures',[r['key'] for r in rows if r['source'] in ('observed','retained')])]})


if __name__ == '__main__':
    print(json.dumps(report(Path(sys.argv[1])), indent=2, sort_keys=True))
