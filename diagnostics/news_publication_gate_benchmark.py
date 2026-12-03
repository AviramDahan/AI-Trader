"""Score offline editorial decisions against labels frozen separately from the policy."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys

SERVER = Path(__file__).resolve().parents[1] / 'service' / 'server'
sys.path.insert(0, str(SERVER))

from news_publication_gate import VERSION, YAHOO_PROVIDERS, decide


LABELS = {'urgent', 'useful', 'noise', 'uncertain', 'analyst', 'company_report'}
SPECIALIST_TOPICS = {'analyst': 'analyst_update', 'company_report': 'company_report'}


def score(sample, annotation):
    if annotation['sample_sha256'] != hashlib.sha256(sample).hexdigest():
        raise ValueError('labels_do_not_match_frozen_sample')
    cases = json.loads(sample)['cases']
    labels = annotation['labels']
    if len(cases) != len(labels) or {case['label_id'] for case in cases} != set(labels):
        raise ValueError('unlabeled_or_duplicate_cases')
    by_cohort = defaultdict(Counter)
    case_rows = []
    for case in cases:
        case_id = case['label_id']
        gold = labels[case_id]['class']
        if gold not in LABELS:
            raise ValueError(f'invalid_label:{case_id}')
        row = {**case['source'], 'title': case['title'], 'published_at': case['published_at'],
               'source_facts_json': json.dumps({'source_excerpt': case['excerpt']})}
        result = decide(row, case['topic'], watched=case['watched'])
        counts = by_cohort[case['cohort']]
        counts['cases'] += 1
        counts[gold] += 1
        counts['review'] += result.disposition == 'review'
        evidence_only = result.disposition in {'direct', 'digest', 'specialist'}
        counts['evidence_only_accepted'] += evidence_only
        if gold == 'noise':
            counts['noise_held'] += result.disposition == 'hold'
            counts['noise_promoted'] += result.disposition in {'direct', 'digest', 'specialist'}
        if gold in {'urgent', 'useful', *SPECIALIST_TOPICS}:
            counts['useful_held'] += result.disposition == 'hold'
            counts['valuable_missing_with_evidence_only'] += not evidence_only
        if gold == 'uncertain':
            counts['uncertain_held'] += result.disposition == 'hold'
            counts['uncertain_promoted'] += result.disposition in {'direct', 'specialist'}
        if gold == 'urgent':
            expected = 'digest' if row['provider'] in YAHOO_PROVIDERS else 'direct'
            counts['urgent_understood'] += result.disposition == expected
            counts['urgent_demoted'] += expected == 'direct' and result.disposition in {'digest', 'hold'}
        if gold in SPECIALIST_TOPICS:
            counts['specialist_preserved'] += result.topic == SPECIALIST_TOPICS[gold]
        case_rows.append(dict(case_id=case_id, cohort=case['cohort'], label=gold, direction=result.disposition,
                              topic=result.topic, reason=result.reason, event_status=result.event_status))
    policy = hashlib.sha256()
    for name in ('news_publication_gate.py', 'news_publication_review.py', 'news_analyst_routing.py',
                 'news_event_evidence.py', 'news_public_noise.py', 'news_copy.py', 'news_events/macro_rules.py'):
        policy.update(name.encode() + b'\0' + (SERVER / name).read_bytes())
    policy_sha256 = policy.hexdigest()
    return {'policy': VERSION, 'policy_sha256': policy_sha256, 'sample_sha256': annotation['sample_sha256'],
            'by_cohort': by_cohort, 'cases': case_rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample', type=Path)
    parser.add_argument('labels', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = score(args.sample.read_bytes(), json.loads(args.labels.read_bytes()))
    if args.output:
        args.output.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'cases'}, indent=2))


if __name__ == '__main__':
    main()
