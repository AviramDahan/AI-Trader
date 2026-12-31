"""Synthetic controls. No network or dispatch."""
from dataclasses import replace
from itertools import permutations
import pytest
from event_shadow import proposals
from shadow_batch import Sample, Input, select

START = '2026-09-03T12:00:00Z'
END = '2026-09-03T17:00:00Z'
RATE = 'US 3-YEAR NOTE HIGH YIELD ACTUAL 4.2% (FORECAST -, PREVIOUS 4.0%) $MACRO'
COVER = 'US 3-YEAR NOTE BID-TO-COVER ACTUAL 2.6 (FORECAST -, PREVIOUS 2.3) $MACRO'
BILL = 'US 8-WEEK BILL HIGH YIELD ACTUAL 3.7% (FORECAST -, PREVIOUS 3.4%) $MACRO'
CPI = 'Canada CPI YOY ACTUAL 2.8% (FORECAST 2.5%, PREVIOUS 2.7%)'
SALES = 'Germany RETAIL SALES MOM ACTUAL -1.2% (FORECAST 0.1%, PREVIOUS -0.5%)'
OIL = 'NYMEX WTI crude futures settle at $72.10 a barrel, down $1.20, 1.64%'


def item(k, *lines, release='', published='2026-09-03T13:10:00Z', **kwargs):
    s = Sample(k, 'fixture', lines[0], '\n'.join(lines) if len(lines)>1 else '',
               published=published, **kwargs)
    return Input(s, '2026-09-03T13:12:00Z', release=release)


def run(*rows, **kwargs):
    return proposals(rows, cutoff=START, as_of=END, **kwargs)


def test_two_events_three_lines():
    row = item('report', RATE, BILL, COVER+'|FJ')
    picks, reasons = run(row)
    assert len(picks)==2 and not reasons
    assert sorted(len(p['evidence']) for p in picks.values()) == [1,2]
    assert sorted(v[1] for p in picks.values() for v in p['evidence'].values()) == [0,1,2]
    assert not run(row, receipts=list(picks))[0]


@pytest.mark.parametrize('second', [SALES, CPI.replace('YOY','MOM'), CPI.replace('Canada','France'), RATE])
def test_independent_releases(second):
    picked, _ = run(item('packet', CPI, second))
    assert len(picked)==2
    assert len({p['subject'] for p in picked.values()})==2


def test_conflicting_metric_is_not_two_alerts():
    rows = [item('a',RATE,BILL), item('b',RATE.replace('4.2%', '4.3%'))]
    picks, reasons = run(*rows)
    assert len(picks)==1 and next(iter(picks.values()))['subject'][2]=='8-week'
    assert set(reasons.values())=={'conflicting_event'}


def test_same_round_distinct_sources_and_restart():
    rows = [item('a',RATE,release='r1'),item('b',COVER,release='r1'),
            item('c', RATE.replace('4.2%', '4.20%'), release='r1',published='2026-09-03T13:11:00Z')]
    snapshot, _ = run(*rows)
    assert len(snapshot)==1
    group = next(iter(snapshot.values()))
    assert not group['provisional'] and group['evidence']['high yield'][0]=='c'
    for order in permutations(rows):
        assert run(*order)[0]==snapshot
    assert not run(*rows,receipts=snapshot)[0]
    assert len(run(*rows,item('other', RATE,release='r2'))[0])==2


def test_no_authoritative_round_is_provisional():
    picks, _ = run(item('wire',RATE),item('wire2',COVER))
    assert len(picks)==1 and next(iter(picks.values()))['provisional']


@pytest.mark.parametrize('bad', [
    'Earlier forecast from a previous report', 'Deal cancelled', RATE.replace('4.2%', '4.2'),
    COVER.replace('2.6','-2.6'), BILL.replace('8-WEEK','8-YEAR'),
    BILL.replace('$MACRO','AUCTION DATE 2026-09-04'), CPI.replace('2.8%', '2.8'),
    'Company sells bonds at 4%', ' ', 'other' * 74,
])
def test_no_partial_extraction(bad):
    row = item('bad',RATE,bad,BILL) if bad!=' ' else item('bad', RATE, 'uncertain '+bad)
    assert not run(row)[0]


def test_opaque_story_unchanged():
    rows=[item('x','Federal Reserve cuts rates by 25 basis points')]
    assert run(*rows)==select(rows,cutoff=START,as_of=END)


def test_no_enrichment_from_unverified_context():
    row = item('a', RATE, BILL)
    assert not run(replace(row,sample=replace(row.sample, title=COVER)))[0]
    assert not run(row,budget=1)[0]
    assert not run(replace(row,event_at='2026-08-10T12:01:00Z'))[0]
    assert not run(item('a',RATE,BILL,observed_reason='unrelated'))[0]
    assert not run(item('a', RATE, *([BILL]*8)))[0]


def test_different_providers_for_same_release():
    a = item('one', OIL, CPI, release='one-round')
    b = item('two', OIL, release='one-round', provider='yahoo_priority')
    proposals_, _ = run(a,b)
    assert len(proposals_)==2
    price, = [v for v in proposals_.values() if 'price' in v['evidence']]
    assert price['sources']==['one','two']
    assert run(b,a)[0]==proposals_


def test_missing_instrument_cannot_duplicate_verified_class():
    a = item('classified', RATE, release='sale')
    b = item('other', COVER.replace(' NOTE', ''), release='sale')
    assert not run(a,b)[0]


def test_same_notional_different_scales_and_contradiction():
    a = item('rate', RATE.replace('$MACRO','OFFERED $2 BLN'))
    b = item('cover', COVER.replace('$MACRO','OFFERED $2000 MLN'))
    c = item('different', COVER.replace('$MACRO','OFFERED $3 BLN'))
    assert len(run(a,b)[0])==1
    assert not run(a,c)[0]


def test_after_confirmation_late_component_is_not_a_second_post():
    first, _ = run(item('a',RATE))
    more, reasons = run(item('b',COVER), receipts=first)
    assert not more and reasons['b']=='confirmed_or_revision'


def test_two_regions_same_term_and_no_issuer_carry_over():
    a = RATE.replace(' NOTE','')
    b = a.replace('US','Canada',1)
    assert len(run(item('a',a,b))[0])==2
    assert not run(item('b',a,b.removeprefix('Canada ')))[0]


def test_stale_envelope_and_no_inherited_source():
    assert not run(item('a',RATE,COVER,published='2026-09-02T13:10:00Z'))[0]
    assert not run(item('b',RATE,COVER,provider='unverified'))[0]
    assert not run(item('c',RATE,COVER.replace('2.6','2.3')))[0]


@pytest.mark.parametrize('join', [' ', '-', ' to ', '-to ', ' to-'])
def test_cover_spelling(join):
    text = COVER.replace(' NOTE','').replace('BID-TO-COVER','BID'+(join+'TO'+join if len(join)==1 else join)+'COVER')
    result, _ = run(item('variation',text))
    assert list(next(iter(result.values()))['evidence'])==['bid-to-cover']


def test_same_release_missing_time_and_contradiction():
    a = item('a',RATE,release='R')
    b = replace(item('b',RATE,release='R'),event_at=START)
    assert len(run(a,b)[0])==1
    assert not run(b,receipts=run(a)[0])[0]
    assert not run(replace(a,event_at='2026-09-03T12:01:00Z'),b)[0]
    assert not run(a,item('unknown',RATE))[0]
    assert len(run(a,item('other',RATE,release='next'))[0])==2


def test_one_release_conflicting_auction_dates():
    a = RATE.replace('$MACRO','AUCTION DATE 2026-09-03')
    b = COVER.replace('$MACRO','AUCTION DATE 2026-09-02')
    result,_ = proposals([item('1',a,release='R'),item('2',b,release='R')],
                          cutoff='2026-09-01T12:00:00Z',as_of=END)
    assert not result


def test_arrival_prefix_enriches_same_identity_without_reposting():
    a = item('first',RATE,BILL)
    b = replace(item('later',COVER), received='2026-09-03T13:12:30Z')
    early, _ = proposals([a,b],cutoff=START,as_of=a.received)
    assert len(early)==2 and all(len(e['evidence'])==1 for e in early.values())
    later, _ = proposals([a,b],cutoff=START,as_of=b.received)
    assert early.keys()==later.keys() and sum(len(e['evidence']) for e in later.values())==3
    assert not proposals([a,b],cutoff=START,as_of=b.received,receipts=early)[0]
    assert not run(a,replace(b,release='unknown-round'),receipts=early)[0]
