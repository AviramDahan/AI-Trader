"""Require an exact, matching collection/assignment from every matrix runner."""
import json
import os
import re
import sys


def verify(outputs, suite, count, sha):
    if not re.fullmatch('[0-9a-f]{40}', sha) or count < 1:
        raise ValueError('invalid_run_identity')
    if set(outputs) != {f'shard_{i}' for i in range(count)}:
        raise ValueError('missing_or_unexpected_shard')
    common = None
    for index in range(count):
        proof = json.loads(outputs[f'shard_{index}'])
        if (proof.pop('index') != index or proof['suite'] != suite
                or proof['count'] != count or proof['sha'] != sha):
            raise ValueError('wrong_shard_identity')
        totals = proof['shard_counts']
        if (len(totals) != count or any(type(n) is not int or n <= 0 for n in totals)
                or sum(totals) != proof['full_count']):
            raise ValueError('invalid_shard_counts')
        for key in ('full_node_ids_sha256', 'assignment_sha256'):
            if not re.fullmatch('[0-9a-f]{64}', proof[key]):
                raise ValueError('invalid_collection_digest')
        if common is not None and proof != common:
            raise ValueError('runners_disagree_on_collection_or_assignment')
        common = proof
    return common


if __name__ == '__main__':
    if os.environ['SHARD_RESULT'] != 'success':
        raise SystemExit('A required test job did not succeed')
    summary = verify(json.loads(os.environ['SHARD_OUTPUTS']), sys.argv[1],
                     int(sys.argv[2]), os.environ['GITHUB_SHA'])
    print('VERIFIED_COLLECTION ' + json.dumps(summary, sort_keys=True))
