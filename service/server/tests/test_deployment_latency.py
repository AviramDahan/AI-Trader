"""Latency regressions without removing release/backup security gates."""
from collections.abc import Mapping
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sec_history as history
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts'))
import readiness_pg_shards as shards
from verify_readiness_shards import verify

ROOT = Path(__file__).resolve().parents[3]


def decision(**extra):
    row = dict.fromkeys(history.REQUIRED_COLUMNS['si_decisions'])
    row.update(scan_id='synthetic', ticker='SYNTH', mode='paper', **extra)
    return row


def test_readiness_regression_parallel_with_unchanged_real_pg_environment():
    jobs = yaml.safe_load((ROOT / '.github/workflows/cloud-readiness.yml').read_text())['jobs']
    regression = jobs['regression']
    pg = jobs['postgres']
    assert not regression.get('needs') and not pg.get('needs')
    assert not regression.get('if') and not pg.get('if')
    assert regression['services'] == pg['services']
    assert regression['env'] == pg['env']
    assert regression['runs-on'] == pg['runs-on']
    commands = [step.get('run', '') for step in regression['steps']]
    assert commands[-1] == 'python -m scripts.readiness_pg_shards --suite backend --index ${{ matrix.shard }} --count 4'
    assert any('postgresql-client-17 age' in command for command in commands)
    for worker in (regression, pg):
        install = next(step for step in worker['steps'] if 'postgresql-client-17 age' in step.get('run', ''))
        assert install['shell'] == 'bash' and 'requirements-telegram-reader.txt &' in install['run']
        assert 'python_deps=$!' in install['run'] and install['run'].strip().endswith('wait "$python_deps"')
    assert pg['strategy'] == {'fail-fast': False, 'matrix': {'shard': list(range(8))}}
    assert regression['strategy'] == {'fail-fast': False, 'matrix': {'shard': list(range(4))}}
    assert jobs['backend']['needs'] == ['regression', 'postgres']
    assert any(step.get('run') == 'python scripts/readiness_pg_shards.py --index ${{ matrix.shard }} --count 8'
               for step in pg['steps'])
    assert all('service/server/tests -q' not in step.get('run', '') for step in pg['steps'])
    assert 'cancel-in-progress: false' in (ROOT / '.github/workflows/hetzner-deploy.yml').read_text()


def test_pg_partitions_are_complete_disjoint_nonempty_and_deterministic():
    parts = shards.partition(ROOT, 2)
    suite = ROOT / 'service/server/tests_pg'
    expected = {p.relative_to(ROOT).as_posix()
                for p in {*suite.rglob('test_*.py'), *suite.rglob('*_test.py')}}
    assert all(parts) and set(parts[0]).isdisjoint(parts[1])
    assert set(parts[0]) | set(parts[1]) == expected
    assert parts == shards.partition(ROOT, 2)


@pytest.mark.parametrize('count', [0, -1, True, 0.5, 100000])
def test_pg_partition_cannot_silently_run_empty_suite(count):
    with pytest.raises(ValueError):
        shards.partition(ROOT, count)


def test_pg_runner_propagates_test_failure_and_uses_all_selected_files(monkeypatch):
    calls = []
    monkeypatch.setattr(shards.pytest, 'main', lambda command, **kw: calls.append((command, kw)) or 7)
    assert shards.main(['--index', '1', '--count', '2']) == 7
    assert calls[0][0] == [str(ROOT / 'service/server/tests_pg'), '-q', '--durations=15']
    plugin = calls[0][1]['plugins'][0]
    assert plugin.index == 1 and plugin.parts == shards.partition(ROOT, 2)


@pytest.mark.parametrize('index', [-1, 2])
def test_pg_runner_rejects_wrong_shard_before_execution(monkeypatch, index):
    monkeypatch.setattr(shards.pytest, 'main', lambda *a, **kw: pytest.fail('invalid shard executed'))
    with pytest.raises(SystemExit):
        shards.main(['--index', str(index), '--count', '2'])


def test_actual_collected_node_ids_partition_without_loss_or_overlap(capsys):
    parts = [['service/server/tests_pg/test_a.py'], ['service/server/tests_pg/test_b.py']]
    original = [SimpleNamespace(nodeid=file + '::test_case[' + str(n) + ']')
                for part in parts for file in part for n in range(3)]
    selected, rejected = [], []
    config = SimpleNamespace(hook=SimpleNamespace(pytest_deselected=lambda **kw: rejected.append(kw['items'])))
    for index in range(2):
        items = list(original)
        shards.ShardCollection(parts, index).pytest_collection_modifyitems(config, items)
        selected.append({item.nodeid for item in items})
    assert not selected[0] & selected[1]
    assert selected[0] | selected[1] == {item.nodeid for item in original}
    assert {item.nodeid for item in rejected[0]} == selected[1]
    assert '"full_count": 6' in capsys.readouterr().out


@pytest.mark.parametrize('case', ['unknown', 'duplicate', 'empty', 'overlap'])
def test_collection_errors_do_not_silently_drop_tests(case):
    parts = [['a.py'], ['b.py']]
    ids = ['a.py::test_one', 'b.py::test_two']
    if case == 'unknown': ids.append('new.py::test_new')
    if case == 'duplicate': ids.append(ids[0])
    if case == 'empty': ids.pop()
    if case == 'overlap': parts[1].append('a.py')
    config = SimpleNamespace(hook=SimpleNamespace(pytest_deselected=lambda **kw: None))
    with pytest.raises(pytest.UsageError):
        shards.ShardCollection(parts, 0).pytest_collection_modifyitems(
            config, [SimpleNamespace(nodeid=node) for node in ids])


def test_non_secret_environment_values_not_decoded_per_archive_row():
    lookups = []

    class Environment(Mapping):
        def __iter__(self):
            return iter(['PUBLIC_SETTING_' + str(i) for i in range(200)] + ['INTERNAL_SECRET'])

        def __len__(self):
            return 201

        def __getitem__(self, name):
            lookups.append(name)
            return 'synthetic-secret-value-not-present'

    row = decision()
    with patch.object(history.os, 'environ', Environment()):
        assert history.row_valid('si_decisions', row) == history.encoded(row)
    assert len(lookups) == 1, 'irrelevant environment values decoded per row'


@pytest.mark.parametrize('name', ['TOKEN', 'PASSWORD', 'SECRET', 'API_KEY', 'PREFIX_API_KEY_SUFFIX'])
def test_secret_checks_are_live_not_cached_across_rows(monkeypatch, name):
    secret = 'synthetic-sensitive-value-123456789'
    row = decision(rejection_reason=secret)
    with patch.dict(os.environ, {}, clear=True):
        history.row_valid('si_decisions', row)
        monkeypatch.setenv(name, secret)
        with pytest.raises(ValueError, match='environment_secret_in_sec_archive'):
            history.row_valid('si_decisions', row)
        monkeypatch.setenv(name, 'changed-sensitive-value-987654321')
        history.row_valid('si_decisions', row)


@pytest.mark.parametrize('value', ['postgresql://synthetic', '-----BEGIN SYNTHETIC PRIVATE KEY'])
def test_generic_secret_patterns_still_block(value):
    with pytest.raises(ValueError, match='secret_pattern_in_sec_archive'):
        history.row_valid('si_decisions', decision(rejection_reason=value))


def test_exact_encoded_bytes_and_identity_guards_unchanged():
    row = decision(rejection_reason='synthetic unicode \u05d0', baseline_rank_score=0.5)
    assert history.row_valid('si_decisions', row) == history.encoded(row)
    row['ticker'] = ''
    with pytest.raises(ValueError, match='identity_invalid'):
        history.row_valid('si_decisions', row)


def test_row_size_and_status_guards_unchanged(monkeypatch):
    monkeypatch.setattr(history, 'MAX_ROW_BYTES', 10)
    with pytest.raises(ValueError, match='row_too_large'):
        history.row_valid('si_decisions', decision())
    monkeypatch.setattr(history, 'MAX_ROW_BYTES', 1024 * 1024)
    row = dict.fromkeys(history.REQUIRED_COLUMNS['si_filing_jobs'])
    row.update(accession='synthetic', status='unrecognized')
    with pytest.raises(ValueError, match='status_invalid'):
        history.row_valid('si_filing_jobs', row)


def test_ci_keeps_independent_scanner_and_research_invocations():
    jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
    assert jobs['regression']['strategy'] == {'fail-fast': False, 'matrix': {'shard': list(range(4))}}
    steps = jobs['regression']['steps']
    assert steps[-3]['run'] == 'python -m scripts.readiness_pg_shards --suite ci --index ${{ matrix.shard }} --count 4'
    assert steps[-2]['run'] == 'python -m pytest service/server/tests/test_stock_scanner.py -q'
    assert steps[-1]['run'] == 'python -m pytest research/tests/test_compare_entry_strategies.py -q'
    assert all(step['if'] == 'matrix.shard == 0' for step in steps[-2:])
    assert jobs['backend']['needs'] == ['regression']


@pytest.mark.parametrize('workflow,job,suite,count', [
    ('ci', 'regression', 'ci', 4),
    ('cloud-readiness', 'regression', 'backend', 4),
    ('cloud-readiness', 'postgres', 'pg', 8),
])
def test_every_worker_is_required_by_the_named_backend_gate(workflow, job, suite, count):
    jobs = yaml.safe_load((ROOT / f'.github/workflows/{workflow}.yml').read_text())['jobs']
    assert jobs[job]['outputs'] == {
        f'shard_{i}': '${{ steps.tests.outputs.shard_' + str(i) + ' }}' for i in range(count)
    }
    gate = jobs['backend']
    assert gate['if'] == '${{ !cancelled() }}'
    check = next(step for step in gate['steps'] if step.get('run') ==
                 f'python3 scripts/verify_readiness_shards.py {suite} {count}')
    assert check['env'] == {
        'SHARD_RESULT': '${{ needs.' + job + '.result }}',
        'SHARD_OUTPUTS': '${{ toJSON(needs.' + job + '.outputs) }}',
    }
    assert all(not item.get('continue-on-error') for item in (gate, jobs[job], check))


def test_balanced_manifests_do_not_split_files_or_reorder_tests(monkeypatch):
    sha = 'a' * 40
    monkeypatch.setenv('GITHUB_SHA', sha)
    parts = [['a.py', 'b.py'], ['c.py']]
    ids = [file + '::case' + str(i) for file, n in [('a.py', 5), ('b.py', 4), ('c.py', 1)]
           for i in range(n)]
    config = SimpleNamespace(hook=SimpleNamespace(pytest_deselected=lambda **kw: None))
    outputs = {}
    for i in range(2):
        plugin = shards.ShardCollection(parts, i, 'backend')
        items = [SimpleNamespace(nodeid=node) for node in ids]
        plugin.pytest_collection_modifyitems(config, items)
        plugin.pytest_collection_finish(SimpleNamespace(items=items))
        assert [item.nodeid for item in items] == ids[5*i:5*i+5]
        outputs[f'shard_{i}'] = json.dumps(plugin.manifest)
        with pytest.raises(pytest.UsageError):
            plugin.pytest_collection_finish(SimpleNamespace(items=items[:-1]))
    assert verify(outputs, 'backend', 2, sha)['full_count'] == 10
    with pytest.raises(ValueError):
        verify({'shard_0': outputs['shard_0']}, 'backend', 2, sha)


@pytest.mark.parametrize('change', [
    dict(index=0), dict(sha='c' * 40), dict(suite='ci'), dict(full_count=5),
    dict(shard_counts=[0, 4]), dict(full_node_ids_sha256='b' * 64),
    dict(assignment_sha256='c' * 64),
])
def test_manifest_gate_fails_closed_on_runner_disagreement(change):
    proof = dict(sha='a' * 40, suite='pg', count=2, full_count=4, shard_counts=[2, 2],
                 full_node_ids_sha256='a' * 64, assignment_sha256='b' * 64)
    outputs = {'shard_0': json.dumps(dict(proof, index=0)),
               'shard_1': json.dumps({**proof, 'index': 1, **change})}
    with pytest.raises(ValueError):
        verify(outputs, 'pg', 2, proof['sha'])


@pytest.mark.parametrize('suite,files', [('pg', shards.ISOLATED_PG_CASES),
                                         ('backend', shards.ISOLATED_UNIT_CASES)])
def test_large_modules_are_disjoint_evenly_distributed_and_order_preserving(suite, files):
    parts = [sorted(files)[::2], sorted(files)[1::2]]
    ids = [path + '::case' + str(i) for path in sorted(files) for i in range(8)]
    config = SimpleNamespace(hook=SimpleNamespace(pytest_deselected=lambda **kw: None))
    taken = []
    for i in range(2):
        items = [SimpleNamespace(nodeid=node) for node in ids]
        shards.ShardCollection(parts, i, suite).pytest_collection_modifyitems(config, items)
        taken.append({item.nodeid for item in items})
        assert all(sum(item.nodeid.startswith(path + '::') for item in items) == 4 for path in files)
        assert [item.nodeid for item in items] == [node for node in ids if node in taken[-1]]
    assert taken[0].isdisjoint(taken[1]) and taken[0] | taken[1] == set(ids)
