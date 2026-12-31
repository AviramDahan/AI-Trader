"""Offline source contracts. No external publisher or system access."""
from dataclasses import replace
import pytest
from shadow_batch import Sample, evaluate, Input, select, instant
from shadow_rss_evidence import rss_evidence

STAMP='2026-08-18T12:00:00Z'
def make(provider,title,excerpt=''):
    return Sample('one','fixture',title,excerpt,provider=provider,published=STAMP)


minutes=make('federal_reserve','Minutes of the Monetary Policy Council, August 3–4, 2026')
incident=make('bbc_business','Pine confirms customer data was exposed during a breach',
              'A breach affected the retailer.')
loss=make('bbc_business','Lake says ransomware attack cost it €12 million',
          'The company found ransomware in its systems.')
flow=make('eia','Canadian oil imports from Norway hit a record high in second quarter 2026',
          'Canadian oil imports from Norway averaged a record 35 thousand barrels per day in the 2nd quarter of 2026.')
accounts=make('bea','U.S. Current Account, 2nd Quarter 2026',
              'The U.S. current-account surplus narrowed by $5 million to $31 million in the second quarter of 2026, according to figures released today.')


@pytest.mark.parametrize('s',[minutes,incident,loss,flow,accounts])
def test_roles(s):
    assert rss_evidence(s,instant(STAMP))
    assert not rss_evidence(replace(s,provider='unknown'),instant(STAMP))
    assert not rss_evidence(replace(s,topic='watchlist_news'),instant(STAMP))
    assert not rss_evidence(replace(s,excerpt='Correction: '+s.excerpt),instant(STAMP))
    d=evaluate([s])[s.key]
    assert d['candidate'],d
    if d.get('second_pass')=='rss':
        assert not d['baseline'] and d['disposition']=='review'
        assert not evaluate([s],budget=0)[s.key]['candidate']


@pytest.mark.parametrize('s',[
    replace(minutes,title=minutes.title.replace('3–4','30–31')),
    replace(minutes,title='Preview: '+minutes.title),
    replace(minutes,title=minutes.title.replace('3–4','4–3')),
    replace(incident,excerpt='The company denied the breach.'),
    replace(incident,title=incident.title.replace('Pine','An analyst')),
    replace(loss,excerpt='The ransomware attack cost €9 million.'),
    replace(loss,title=loss.title.replace('cost','could cost')),
    replace(loss,excerpt=''),
    replace(flow,excerpt=flow.excerpt.replace('Norway','Sweden')),
    replace(flow,title=flow.title.replace('second','first')),
    replace(flow,excerpt=flow.excerpt.replace('averaged','may average')),
    replace(accounts,excerpt=accounts.excerpt.replace('second','third')),
    replace(accounts,title=accounts.title+' forecast'),
    replace(accounts,excerpt='Investment flows were flat.')])
def test_hold(s):
    assert not rss_evidence(s,instant(STAMP))


def test_receipt_and_time():
    rows=[Input(replace(minutes,key=str(i)),STAMP) for i in range(2)]
    first, reasons=select(rows,cutoff=STAMP,as_of=STAMP)
    assert len(first)==1 and 'same_evidence' in reasons.values()
    assert not select(rows,cutoff=STAMP,as_of=STAMP,receipts=first)[0]
    assert not select(rows,cutoff='2026-08-19T00:00:00Z',as_of='2026-08-19T00:01:00Z')[0]
    assert not evaluate([replace(minutes,observed_reason='contradiction')])['one']['candidate']


@pytest.mark.parametrize("excerpt",[
    "The company ruled out exposure of customer data in the breach.",
    "Customers were unaffected by the breach.",
    "The company refuted reports of the breach."])
def test_contradiction(excerpt):
    s=replace(incident,excerpt=excerpt)
    assert not evaluate([s])[s.key]['candidate']


def test_minutes_period_identity():
    later='2026-08-19T00:00:00Z'
    copy=replace(minutes,key='copy',title=minutes.title.replace('–','-'),published=later)
    other=replace(copy,key='other',title=copy.title.replace('3-4','6-7'))
    chosen,_=select([Input(minutes,STAMP),Input(copy,later),Input(other,later)],cutoff=STAMP,as_of=later)
    assert {v['key'] for v in chosen.values()}=={'copy','other'}
