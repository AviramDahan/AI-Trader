"""Partition full pytest collections across isolated CI runners, never a shared DB."""
import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]


SUITES = {'pg': 'tests_pg', 'backend': 'tests', 'ci': 'tests'}

# These two suites use a fresh 'pg' schema per case and no shared class/module
# state. On the first matrix pass they alone drove 150s and 183s workers.
# This is a balancing hint only: discovery never depends on this set.
ISOLATED_PG_CASES = {
    'service/server/tests_pg/test_postgres_news.py',
    'service/server/tests_pg/test_entry_strategies_pg.py',
}

# Each of these slow unit modules resets state with per-case fixtures or
# unittest setUp/tearDown. Everything else remains an intact module.
ISOLATED_UNIT_CASES = {
    'service/server/tests/test_automatic_short.py',
    'service/server/tests/test_backup_release_readiness.py',
    'service/server/tests/test_entry_strategies_integration.py',
    'service/server/tests/test_intraday_lifecycle_independent.py',
    'service/server/tests/test_news_pipeline.py',
    'service/server/tests/test_scanner_engine.py',
}


def partition(root, count, suite_name='pg'):
    suite = root / 'service/server' / SUITES[suite_name]
    # Both pytest default filename patterns; no hand-maintained test allowlist.
    files = sorted({*suite.rglob('test_*.py'), *suite.rglob('*_test.py')})
    if type(count) is not int or not 1 <= count <= len(files):
        raise ValueError('invalid_pg_shard_count_or_empty_suite')
    return [[p.relative_to(root).as_posix() for p in files[index::count]]
            for index in range(count)]


class ShardCollection:
    def __init__(self, parts, index, suite='pg'):
        self.parts, self.index, self.suite = parts, index, suite
        self.manifest = None

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        # Collect the UNCHANGED full suite once (including all import/hooks and
        # parametrization), then partition the actual collected node IDs.
        owners = {file: index for index, part in enumerate(self.parts) for file in part}
        if len(owners) != sum(map(len, self.parts)):
            raise pytest.UsageError('overlapping_pg_file_partitions')
        ids = [item.nodeid for item in items]
        if len(set(ids)) != len(ids):
            raise pytest.UsageError('duplicate_pg_collected_node_ids')
        files = defaultdict(list)
        for node in ids:
            files[node.split('::', 1)[0]].append(node)
        if not files.keys() <= owners.keys():
            raise pytest.UsageError('unassigned_pg_collected_node')
        if len(files) < len(self.parts):
            raise pytest.UsageError('empty_pg_collected_shard')
        # Keep whole files together except for measured independent hot spots.
        # Share those cases evenly first, then assign other files largest-first.
        # Preserve original execution order within each runner.
        independent = ISOLATED_PG_CASES if self.suite == 'pg' else ISOLATED_UNIT_CASES
        weights = [0] * len(self.parts)
        target = {}
        for file in sorted(files, key=lambda path: (path not in independent, -len(files[path]), path)):
            nodes = sorted(files[file])
            batches = ([node] for node in nodes) if file in independent else [nodes]
            for batch in batches:
                owner = min(range(len(weights)), key=weights.__getitem__)
                target.update(dict.fromkeys(batch, owner))
                weights[owner] += len(batch)
        groups = [[] for _ in self.parts]
        for item in items:
            groups[target[item.nodeid]].append(item)
        selected = groups[self.index]
        excluded = [item for index, group in enumerate(groups) if index != self.index for item in group]
        manifest = dict(index=self.index, count=len(groups), full_count=len(ids),
                        shard_counts=list(map(len, groups)),
                        full_node_ids_sha256=hashlib.sha256('\n'.join(sorted(ids)).encode()).hexdigest())
        assignment = [sorted(item.nodeid for item in group) for group in groups]
        manifest.update(suite=self.suite, sha=os.getenv('GITHUB_SHA', ''),
                        assignment_sha256=hashlib.sha256(json.dumps(assignment).encode()).hexdigest())
        self.manifest = manifest
        self.expected = set(assignment[self.index])
        print(self.suite.upper() + '_SHARD_COLLECTION ' + json.dumps(manifest, sort_keys=True), flush=True)
        config.hook.pytest_deselected(items=excluded)
        items[:] = selected

    def pytest_collection_finish(self, session):
        if (not self.manifest or len(session.items) != len(self.expected)
                or {item.nodeid for item in session.items} != self.expected):
            raise pytest.UsageError('shard_selection_changed')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index', required=True, type=int)
    parser.add_argument('--count', required=True, type=int)
    parser.add_argument('--suite', choices=SUITES, default='pg')
    args = parser.parse_args(argv)
    shards = partition(ROOT, args.count, args.suite)
    if not 0 <= args.index < args.count:
        parser.error('shard index outside partition')
    # Same directory/flags as the original gate; the plugin sees full collected
    # node IDs rather than trusting an independently collected filename count.
    directory = ROOT / 'service/server' / SUITES[args.suite]
    command = [str(directory), '-q', '--durations=15']
    if args.suite == 'ci':
        # This file still runs separately in CI, exactly once as before.
        command.append('--ignore=' + str(directory / 'test_stock_scanner.py'))
    plugin = ShardCollection(shards, args.index, args.suite)
    result = pytest.main(command, plugins=[plugin])
    if result == 0 and os.getenv('GITHUB_OUTPUT'):
        if not plugin.manifest:
            raise RuntimeError('missing_shard_manifest')
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
            print(f'shard_{args.index}=' + json.dumps(plugin.manifest, sort_keys=True), file=output)
    return result


if __name__ == '__main__':
    raise SystemExit(main())
