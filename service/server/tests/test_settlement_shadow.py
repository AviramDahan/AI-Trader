"""Reconstructed headline controls only. Timestamps below are synthetic."""
import pytest
from test_event_shadow import item, run, START, END
from shadow_batch import settlement_fields, select

QUOTE = 'NYMEX diesel Jan. futures settle at $3.1516 a gallon'


@pytest.mark.parametrize('line', [
    QUOTE,'NYMEX gasoline January futures settle at $2.4194 a gallon',
    'NYMEX gasoline Jan. futures settle at $2.4168 a gallon',
    'NYMEX diesel January futures settle at $3.0788 a gallon',
    'NYMEX gasoline September futures settle at $2.65 per gallon|FJ',
    'NYMEX diesel Aug futures settle at USD 2.010 per gallon',
])
def test_named_close(line):
    row=item('row',line)
    picks,_=run(row)
    event,=picks.values()
    assert event['evidence']['price']==('row',0,line)
    assert not run(row,receipts=picks)[0]


@pytest.mark.parametrize('bad', [
    QUOTE.replace('Jan. ',''), QUOTE.replace('Jan.','next'), QUOTE.replace('gallon','barrel'),
    QUOTE.replace('settle','could settle'), QUOTE.replace('settle','trade'),
    QUOTE.replace('diesel','Motors'), QUOTE.replace('NYMEX','Analysts expect'),
    QUOTE.replace('$3.1516','$0'), QUOTE.replace('$3.1516','€3.15'),
    QUOTE+' according to traders', QUOTE+' as demand weakens',
    'COMEX copper Feb. futures settle at $4.00 a gallon',
])
def test_invalid(bad):
    assert not settlement_fields(bad)
    assert not run(item('b',bad))[0]


def test_dedup_and_conflict():
    alias = QUOTE.replace('Jan.', 'January').replace('a gallon','/gal')
    a,b=item('a',QUOTE),item('b',alias)
    assert len(run(a,b)[0])==1
    assert not run(a,item('b',alias.replace('3.1516','3.21')))[0]
    assert len(run(a,item('c',QUOTE.replace('Jan.','February')))[0])==2
    assert len(run(a,item('d',QUOTE.replace('diesel','gasoline')))[0])==2


def test_hold_existing_recap_and_stale():
    for line in ('NYMEX gasoline September futures settle at $2.65/gal|FJ', 'NYMEX Nat Gas Jan. futures settle at $2.9870/MMBTU',
                 'COMEX copper Feb. futures settle at $4.01/lb'):
        assert select([item('a',line)],cutoff=START,as_of=END)[1]['a']=='price_or_market_recap'
        assert not run(item('a',line))[0]
    assert not run(item('a',QUOTE,published='2026-07-10T12:00:00Z'))[0]
    assert not run(item('a',QUOTE,provider='yahoo_priority'))[0]
    assert not run(item('a',QUOTE,'It was a preliminary estimate.'))[0]
    assert not run(item('a',QUOTE,observed_reason='source_conflict'))[0]


def test_directional_supplement():
    plain='NYMEX WTI crude Jan. futures settle at $72.10 a barrel'
    rich=plain+', down $1.20, 1.64%'
    a=item('a',plain,release='R')
    b=item('b',rich,release='R')
    first=run(a)[0]
    assert len(first)==1
    combined=run(a,b)[0]
    assert len(combined)==1
    assert next(iter(combined.values()))['evidence']['price'][2]==rich
    assert not run(b,receipts=first)[0]
    assert not run(b,item('c',rich.replace('down','up'),release='R'))[0]
    assert not run(item('wrong',rich.replace('barrel','gallon')))[0]
    assert not run(item('wrong',rich.replace('Jan. ','').replace('barrel','gallon')))[0]


def test_missing_month_is_not_a_second_settlement():
    dated = 'NYMEX WTI crude Jan. futures settle at $72.10 a barrel'
    undated = dated.replace('Jan. ', '') + ', down $1.20, 1.64%'
    a,b = item('a',dated,release='R'),item('b',undated,release='R')
    assert not run(a,b)[0]
    assert run(a)[0] and run(b)[0]
    assert not run(a,receipts=run(b)[0])[0]
    assert not run(b,receipts=run(a)[0])[0]
    assert len(run(a,item('c',dated.replace('Jan.', 'Feb.'),release='R'))[0])==2
