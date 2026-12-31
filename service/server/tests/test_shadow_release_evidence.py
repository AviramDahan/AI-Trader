"""Reconstructed, non-live source shapes. Dates and forecasts are fixtures."""
import pytest
from dataclasses import replace
from test_event_shadow import item,run
from shadow_batch import evaluate,instant
from shadow_release_evidence import legal_evidence,pmi_print

M='China NBS Manufacturing PMI Actual 49.5 (Forecast 49.5, Previous 49.4)'
N='China NBS Non-Manufacturing PMI 50.0 vs 49.7 previous'
C='China NBS Composite PMI 50.4'
RULE=('Indonesia promulgates PMK95/2026 on 2026-12-28, effective 2026-12-28: '
      'designated miners must pay the shortfall between 60% of defined total economic benefit and existing state receipts.')


@pytest.mark.parametrize('bundle',[(M,N,C),('; '.join([N,M,C]),),(M+'; '+C,)])
def test_components(bundle):
    seen,_=run(item('original',M))
    x,=seen.values()
    assert (x['actual'],x['previous'],x['forecast'])==('49.5','49.4','49.5')
    new,_=run(item('combined',*bundle),receipts=seen)
    parts={v['subject'][-1]:v for v in new.values()}
    assert set(parts)==({'nonmanufacturing','composite'} if N in ' '.join(bundle) else {'composite'})
    assert parts['composite']['previous'] is None
    assert all(x['topic']=='macro_news' and x['forecast'] is None for x in new.values())
    if 'nonmanufacturing' in parts:
        assert parts['nonmanufacturing']['previous']=='49.7'
    assert not run(item('repeat',*bundle),receipts=set(seen)|set(new))[0]


def test_independent_sources():
    t=M.replace('China NBS','Canada').replace('Manufacturing','Services')
    p,_=run(item('one',t),item('two',t.replace('Forecast 49.5','Forecast 49.6')))
    v,=p.values()
    assert v['forecast']=={'one':'49.5','two':'49.6'}[v['forecast_source']]
    assert len(run(item('a',t),item('b',t.replace('Services','Flash Services')))[0])==2
    assert not run(item('one',t),item('two',t.replace('Actual 49.5','Actual 49.6')))[0]
    assert not run(item('one',t),item('two',t.replace('Previous 49.4','Previous 49.6')))[0]


@pytest.mark.parametrize('s',['River Manufacturing PMI 48','China Forecast PMI 48',
    'China Composite PMI forecast 56','France Services PMI 102','China Composite PMI 50%',
    'China NBS Composite PMI 50.4 vs 49.7','China NBS Composite PMI 50.4 vs 49.7 expected'])
def test_no_guess(s):
    assert pmi_print(s) is None


def evidence(t,provider='telegram_channels',day='2026-12-28',body=''):
    sample=item('a',t,provider=provider,published=day+'T12:00:00Z').sample
    sample=replace(sample,excerpt=body)
    return legal_evidence(sample,instant(sample.published))


def test_announced_effective_not_republication():
    kind,f=evidence(RULE)
    assert kind=='scoped_obligation' and f['share']=='60' and f['scope']=='designated miners'
    assert f['offset']=='existing state receipts' and f['base']=='defined total economic benefit'
    assert not evidence(RULE,day='2026-12-29')
    later=RULE.replace('effective 2026-12-28','effective 2027-02-01').replace('Indonesia','Norway').replace('60%','45%')
    assert evidence(later)[1]['effective']=='2027-02-01'
    assert not evidence(later,day='2027-02-01')
    for invalid in ('all miners','60%','existing state receipts','defined total economic benefit'):
        assert not evidence(RULE.replace(invalid,'') if invalid!='all miners' else RULE.replace('designated miners',invalid))
    assert not evidence(RULE,body='The rule was withdrawn.')


@pytest.mark.parametrize('provider,title',[
 ('telegram_channels','Federal court upholds Cedar export ban'),
 ('bbc_business','Appeals court blocks Pine merger with Cedar'),
 ('ecb','Central Bank publishes monetary policy statement'),
 ('federal_reserve','Agencies adopt final rules for regulatory capital')])
def test_official_actions(provider,title):
    s=item('a',title,provider=provider).sample
    assert evaluate([s])['a']['candidate']
    assert evidence(title,provider)
    for prefix in ('Opinion: ','Previously ','Why ','Draft ','Yesterday '):
        assert not evidence(prefix+title,provider)
    assert not evidence(title,provider,body='The order was overturned.')
    assert not evidence(title,'unknown')


@pytest.mark.parametrize('period,ok',[
 ('December 3-4, 2027',False),('February 30, 2028',False),('February 30, 2026',False),
 ('August 21–20',False),('August 11-12 FOMC',True),('August 8, 2026',True),
 ('August 8, 2024',False),('December 4',False)])
def test_policy_period(period,ok):
    title='Central Bank releases economic projections from the '+period+' meeting'
    assert bool(evidence(title,'ecb',day='2026-09-03'))==ok


def test_agency_alias():
    first,_=run(item('one',M,release='measured'))
    alias=M.replace('NBS','Official')
    new,_=run(item('combined',alias,N,release='measured'),receipts=first)
    assert [v['subject'][-1] for v in new.values()]==['nonmanufacturing']
    assert run(item('private',M.replace('NBS','S&P Global'),release='measured'),receipts=first)[0]
    assert run(item('next',alias,release='new'),receipts=first)[0]


def test_punctuation():
    title='Central Bank finalizes rule on banks’ regulatory capital'
    assert evidence(title,'ecb') and evidence(title.replace('’',chr(39)),'ecb')


@pytest.mark.parametrize('provider,headline',[
    ('ecb','ECB updates macroprudential policy strategy for banking sector focusing on build-up of releasable capital buffers'),
    ('federal_reserve','Federal Reserve Board revises its financial stability policy framework on bank capital'),
    ('ecb','European Central Bank adopts monetary policy strategy for interest rates')])
def test_systemic_strategy(provider,headline):
    assert evidence(headline,provider)[0]=='official_strategy_update'
    s=item('release',headline,provider=provider).sample
    assert evaluate([s])['release']['candidate']
    for prefix in ('Economist says ', 'Proposed ', 'Previously ', 'Analysis: '):
        assert not evidence(prefix+headline,provider)
    assert not evidence(headline,provider,body='An official said the change remains unconfirmed.')
    assert not evidence(headline,'bbc_business')


@pytest.mark.parametrize('headline',[
    'Central Bank updates its monetary policy strategy for office facilities',
    'ECB wage tracker at 2.7% in 2027',
    'European Central Bank proposes monetary policy strategy for interest rates',
    'Governor revises monetary policy strategy for interest rates',
    'ECB updates monetary policy strategy on interest rates effective 2024'])
def test_do_not_infer_policy_from_metric_or_outdated_scope(headline):
    assert not evidence(headline,'ecb')
