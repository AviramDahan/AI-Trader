"""Offline shadow boundary tests. No DB, dispatch, HTTP or model."""
from dataclasses import replace
import itertools
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from admission_shadow import Sample
from shadow_batch import evaluate, select, Input, MAX_BATCH, MAX_RECHECKS
from shadow_benchmark import report


START = '2026-08-11T12:00:00Z'
END = '2026-08-11T13:00:00Z'
PRINT = 'US CPI YOY ACTUAL 3.1% (FORECAST 3.2%, PREVIOUS 3.3%)'
NOTE = 'US 5-YEAR NOTE HIGH YIELD ACTUAL 4.21% (FORECAST -, PREVIOUS 4.23%) $MACRO|FJ'


def record(key='a', title=PRINT, pub='2026-08-11T12:36:00Z',
           received='2026-08-11T12:36:04Z', event='', release='economy:round1', **kw):
    return Input(Sample(key, 'fixture', title, published=pub, **kw), received, event, release)


def run(items, **kw):
    return select(items, cutoff=START, as_of=END, **kw)


def test_order_restart_and_persisted_evidence():
    relay = record('relay', PRINT + '|FJ')
    fresh = record('fresh', PRINT.replace('US', 'United States', 1).replace('3.1%', '3.10%'),
                   pub='2026-08-11T12:37:00Z', received='2026-08-11T12:37:01Z')
    other = record('other', PRINT.replace('YOY', 'MOM'))
    items = [relay, fresh, other]
    chosen, rejected = run(items)
    assert {v['key'] for v in chosen.values()} == {'fresh', 'other'}
    assert rejected == {'relay': 'same_evidence'}
    for order in itertools.permutations(items):
        assert run(order) == (chosen, rejected)
    receipts = json.loads(json.dumps(list(chosen)))
    retry, reasons = run([relay, fresh, other], receipts=receipts)
    assert not retry and set(reasons.values()) == {'already_confirmed'}
    assert len(run([relay], receipts=[])[0]) == 1


def test_cross_provider_copy_and_simultaneous_snapshots():
    title = 'Federal Reserve cuts rates by 25 basis points'
    a = record('wire', title)
    b = record('syndicated', title, provider='yahoo_priority', received='2026-08-11T12:36:12Z')
    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.map(run, [[a,b], [b,a]])
    assert left == right and len(left[0]) == 1
    assert next(iter(left[0].values()))['key'] == 'wire'
    assert run([b], receipts=left[0])[0] == {}


@pytest.mark.parametrize('field,replacement', [
    ('3.1%', '3.9%'), ('YOY', 'MOM'), ('US', 'Canada'), ('3.2%', '3.8%'),
    ('3.2%', '-'), ('CPI', 'PPI'), ('3.3%', '-3.3%'),
])
def test_keep_changes(field, replacement):
    first = run([record()])[0]
    assert len(first) == 1
    assert len(run([record('v2', PRINT.replace(field, replacement, 1))], receipts=first)[0]) == 1


def test_same_numbers_distinct_release_and_audience():
    first = run([record()])[0]
    assert len(run([record('later', release='economy:round2')], receipts=first)[0]) == 1
    # No inferred cross-source equivalence without an upstream link.
    assert len(run([record('one', release=''), record('two', PRINT+'|FJ', release='')])[0]) == 2


@pytest.mark.parametrize('kwargs', [
    {'pub': ''}, {'pub':'invalid'}, {'pub':'2026-08-11T11:59:00Z'},
    {'pub':'2026-08-11T12:36:05Z'}, {'received':'2026-08-11T13:00:01Z'},
    {'event':'2026-07-20T11:00:00Z'}, {'event':'2026-08-11T12:39:04Z'},
    {'event':'2026-08-11'}, {'received':'2026-08-11T12:36:05'},
])
def test_no_stale_future_or_lookahead(kwargs):
    good = record()
    bad = record('bad', **kwargs)
    assert run([bad,good])[0] == run([good])[0]
    assert run([bad])[1] == {'bad':'outside_or_unknown_window'}


def test_same_instant_with_zone_offset():
    assert run([record(pub='2026-08-11T15:36:00+03:00')]) == run([record()])


def test_budget_and_guards():
    row = record(title=NOTE).sample
    assert not evaluate([row], budget=0)['a']['candidate']
    assert evaluate([row], budget=1)['a']['candidate']
    assert not evaluate([replace(row, excerpt='withdrawn')])['a']['candidate']
    assert not evaluate([replace(row, provider='yahoo_priority')])['a']['candidate']
    with pytest.raises(ValueError):
        evaluate([row], budget=MAX_RECHECKS+1)
    with pytest.raises(ValueError):
        evaluate([row, row])
    with pytest.raises(ValueError):
        run(itertools.repeat(record(), MAX_BATCH+1))
    with pytest.raises(ValueError):
        select([], cutoff=END, as_of=START)


@pytest.mark.parametrize('title', [
    NOTE.replace('US ', 'Company '), NOTE.replace('NOTE', 'BILL'),
    NOTE.replace('4.21%', '4.21'), NOTE.replace('4.21%', '4.23%'),
    NOTE.replace('ACTUAL', 'EXPECTED'), NOTE.replace('4.23%', '-'),
    NOTE + ' preliminary, under review',
    'US 10-YEAR NOTE BID-TO-COVER ACTUAL 0 (FORECAST -, PREVIOUS 2.4)',
    'US 10-YEAR NOTE BID-TO-COVER ACTUAL -1 (FORECAST -, PREVIOUS 2.4)',
])
def test_no_second_pass_upgrade(title):
    r = evaluate([record(title=title).sample])['a']
    assert r['candidate'] == r['baseline']


def test_no_payload_or_provider_mutations():
    current = record(title=NOTE)
    neighbor = record('b', NOTE.replace('5-YEAR','10-YEAR'))
    proposals, skipped = run([current,neighbor],budget=1)
    assert len(proposals)==1 and len(skipped)==1
    assert current.sample.title == NOTE


def test_labelled_pilot(tmp_path):
    import json
    rows=[dict(key=str(i),source='fixture',provider='telegram_channels',
               topic='market_news',day='2026-02-09',published='2026-02-09T12:20:00Z',
               received='2026-02-09T12:20:03Z',title=t)
          for i,t in enumerate((NOTE,NOTE,PRINT))]
    labels=dict(yes=['0','1'],no=[],uncertain=['2'],same_event=[['0','1']])
    for name, data in [('headlines',rows),('labels',labels)]:
        (tmp_path/f'shadow_{name}.json').write_text(json.dumps(data),encoding='utf8')
    result = report(tmp_path)
    assert result['selected']['baseline']['excluded']==1
    assert result['selected']['candidate']['extra_same_event_rows']==1
    assert result['timed_check']['inputs']==3
    assert result['timed_check']['replayed_proposals']==0
    assert result['timed_check']['proposals']==2


@pytest.mark.parametrize('day', ['2025-08-11','2026-08-10','2026-08-12','2026-02-30'])
def test_publication_cannot_refresh_dated_auction(day):
    title = NOTE.replace(' $MACRO', f' AUCTION DATE {day} $MACRO')
    assert not run([record(title=title)])[0]


def test_date_only_is_not_an_invented_instant():
    dated = NOTE.replace(' $MACRO', ' AUCTION DATE 2026-08-11 $MACRO')
    assert run([record(title=dated)])[0]
    # UTC midnight is still the preceding US auction day.
    item = record(title=dated, pub='2026-08-12T00:01:00Z', received='2026-08-12T00:01:03Z')
    assert select([item], cutoff=START, as_of=item.received)[0]
    fresh_article = record(title=dated, pub='2026-08-12T14:01:00Z', received='2026-08-12T14:02:00Z')
    assert not select([fresh_article], cutoff='2026-08-12T14:00:00Z', as_of=fresh_article.received)[0]
    false_anchor = replace(fresh_article, event_at='2026-08-12T14:00:00Z')
    assert not select([false_anchor], cutoff=START, as_of=fresh_article.received)[0]


@pytest.mark.parametrize('wire', [
    'US ADVANCE GOODS TRADE BALANCE ACTUAL -162.7B (FORECAST -146.4B, PREVIOUS -149.68B) $MACRO|FJ',
    'Canadian TRADE BALANCE ACTUAL -3.5B (FORECAST -1.4B, PREVIOUS 0.5B) $MACRO|FJ',
])
def test_cross_source_identity_after_direct_admission(wire):
    a = record('wire', wire)
    b = record('other', wire.removesuffix('|FJ'), provider='yahoo_priority',
               pub='2026-08-11T12:36:01Z')
    assert all(d['candidate'] for d in evaluate([a.sample,b.sample]).values())
    picks, skipped = run([a,b])
    assert len(picks) == 1 and skipped == {'wire':'same_evidence'}
    assert not run([a], receipts=picks)[0]
    assert len(run([replace(b, release='next')], receipts=picks)[0]) == 1


def test_revision_and_precise_figures():
    trade = 'US ADVANCE GOODS TRADE BALANCE ACTUAL -162.7B (FORECAST -146.4B, PREVIOUS -149.68B) $MACRO|FJ'
    prior = run([record('old', trade)])[0]
    for replacement in ['-149.67B', '-149.68B revised']:
        assert run([record('new', trade.replace('-149.68B',replacement))], receipts=prior)[0]
    a = record('a', event='2026-08-11T12:35:00Z')
    b = record('b', event='2026-08-11T15:35:00+03:00')
    assert len(run([a,b])[0]) == 1
    assert len(run([a,replace(b,event_at='2026-08-11T12:33:00Z')])[0]) == 2


def test_survey_direct_vs_recheck_and_rejected_peer():
    title = 'DALLAS FED MFG. BUS. INDEX ACTUAL -1.9 (FORECAST 5, PREVIOUS 6.80) $MACRO|FJ'
    direct = record('direct', title)
    second = record('second', title.removesuffix('|FJ'))
    held = record('held', title.removesuffix('|FJ'), provider='yahoo_priority')
    assert evaluate([second.sample])['second']['second_pass'] == 'confirmed'
    picks, skipped = run([direct,second,held])
    assert len(picks) == 1 and skipped == {'second':'same_evidence', 'held':'material_change_not_established'}
