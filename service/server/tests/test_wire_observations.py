"""Offline reconstructions only. No live data or delivery adapter."""
from unittest.mock import Mock
import pytest
from test_news_single_pass import public
from test_event_shadow import item, run
from news_quality import checked_duplicate, public_headline_complete, translate_public_news
from news_copy import complementary_text
from news_macro_routing import is_macro_story
from news_inventory_print import inventory_copy, inventory_print
from news_public_noise import public_noise_reason
from news_hourly_digest import _route
from news_publication_gate import decide

LINES = [
    'EIA COMMERCIAL CRUDE OIL INVENTORIES ACTUAL +5M',
    'EIA GASOLINE INVENTORIES ACTUAL -463K',
    'EIA DISTILLATE FUEL INVENTORIES ACTUAL +4.383M',
    'EIA CUSHING CRUDE STOCKS ACTUAL -0.039M',
]
WIRE = LINES[1]+' (FORECAST +1.4M, PREVIOUS -300K) $MACRO|FJ'


@pytest.mark.parametrize('title,words', [
    (LINES[0],('מסחרי','עלייה של 5 מיליון')),
    (LINES[1],('הבנזין','ירידה של 463 אלף')),
    (LINES[2],('התזקיקים','עלייה של 4.383 מיליון')),
    (LINES[3],('בקושינג','ירידה של 0.039 מיליון')),
    (WIRE,('ירידה של 463 אלף','תחזית במקור — עלייה של 1.4 מיליון','שינוי קודם — ירידה של 300 אלף')),
])
def test_translate_and_route(public,monkeypatch,title,words):
    import scanner_engine
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID','212')
    monkeypatch.setattr(scanner_engine,'_ollama_json',Mock(side_effect=AssertionError))
    row = dict(public,title=title,provider='telegram_channels')
    result = translate_public_news(row,explain=True)
    assert all(t in result['title_he'] for t in words)
    assert _route(row,'market_news',result['title_he']) == 'macro_news'
    assert not result['summary_he']


@pytest.mark.parametrize('title',[
    'EIA GASOLINE INVENTORIES AT 247M', 'EIA CRUDE STOCKS ACTUAL 2%',
    'API CRUDE STOCKS ACTUAL 5M', 'US distillate sales 4M', 'EIA weekly production 50K',
    'EIA GASOLINE INVENTORIES FORECAST 3M', 'EIA crude oil stocks actual 490 million gallons',
    'Cedar earnings jump after '+LINES[1], LINES[0]+' forecast', LINES[0]+' per day',
])
def test_no_inferred_delta(title):
    assert not inventory_print(title)


def test_bundle_keeps_independent_deltas_and_receipts():
    bundle = item('a',*LINES)
    picks,_ = run(bundle)
    assert len(picks)==4
    assert set(v['subject'][1] for v in picks.values())=={'gasoline','cushing','commercial','distillate'}
    assert not run(bundle, receipts=picks)[0]
    assert not inventory_copy(LINES[0],'\n'.join(LINES))
    assert not run(item('x',LINES[1],'correction pending'))[0]


def test_inventory_identity():
    a = item('one',WIRE)
    b = item('two',WIRE.replace('-463K','-0.463M').replace('1.4M','1.35M'))
    assert len(run(a,b)[0]) == 1
    assert not run(a,item('c',WIRE.replace('-463K','+463K')))[0]
    assert len(run(a,item('c',WIRE.replace('GASOLINE','DISTILLATE')))[0])==2
    facts = dict(title=WIRE,source_excerpt='')
    assert checked_duplicate(42, facts, [dict(id=42,title=WIRE.replace('GASOLINE','DISTILLATE'))])==0
    assert checked_duplicate(42, facts, [dict(id=42,title=WIRE.replace('-463K','+463K'))])==0
    assert checked_duplicate(42, facts, [dict(id=42,title=WIRE)])==42


SUIT = 'FTC sues Roblox for allegedly deceiving parents about child safety'
SUPPLY = "Oil export operations through Iraq's southern terminals continue despite attacks on tankers"
DEAL = "US Treasury's Bessent: US and China have agreed to a six-month extension of the Busan agreement"


@pytest.mark.parametrize('line,reason',[
    (SUIT,'reported_lawsuit'),(SUPPLY,'reported_supply_status'),(DEAL,'attributed_extension'),
    ('SEC sues North Bay for allegedly misleading investors about sales','reported_lawsuit'),
    ("Gas export operations through Norway's ports resume despite flooding",'reported_supply_status'),
    ("UK Trade Ministry's Hill: UK and Japan have agreed to a two-year extension of the Harbor agreement",
     'attributed_extension')])
def test_asserted_action(line,reason):
    row = item('one',line)
    picks,_ = run(row)
    assert len(picks)==1
    proposal = next(iter(picks.values()))
    assert proposal['reason']==reason
    evidence=proposal['assertion_evidence']
    assert evidence['assertion']==line
    if reason=='reported_lawsuit':
        assert evidence['status']=='lawsuit_reported_allegations_unproven'
        assert decide(dict(title=line,provider='telegram_channels'),'market_news').reason=='unconfirmed_development'
    assert not run(row,receipts=picks)[0]
    assert not run(item('x',line,'The report was withdrawn'))[0]


@pytest.mark.parametrize('title',[SUIT.replace('sues','may sue'),SUPPLY.replace('continue','might continue'),
    DEAL.replace('have agreed','could agree'),DEAL.replace('six-month','possible'),
    "Militia: Attacked energy storage facility in a neighboring country"])
def test_no_invention(title):
    assert not run(item('x',title))[0]


def reason(title,body=''):
    return public_noise_reason(dict(title=title,source_excerpt=body,published_at='2026-12-30T12:00:00Z',
                                    provider='yahoo_priority'))


@pytest.mark.parametrize('title',[
    'Cedar reports Q2 earnings on August 4', 'Nova shares jumped $39.52 after CEO return on November 23',
    'If you bought Orion stock in 2000 how much would you have in 2002?',
])
def test_old_or_hypothetical(title):
    assert reason(title)=='public_news_dated_retrospective'


def test_date_belongs_to_same_event():
    title='Cedar reports Q2 earnings'
    assert reason(title,title+' on August 4')=='public_news_dated_retrospective'
    for body in ['Other reports Q2 earnings on August 4',title+' on December 30',
                 'On August 4 Cedar opened a plant.',title+' on August 4. Today it issued new guidance.']:
        assert reason(title,body)!='public_news_dated_retrospective'


def test_minutes():
    source='FOMC minutes: members discussed economic uncertainty'
    text='פרוטוקול הפד מצביע על אי ודאות כלכלית'
    assert public_headline_complete(source,text)
    assert not complementary_text(text,text)
    assert complementary_text(text,text+'\nחלקם צפו ירידה באינפלציה')=='חלקם צפו ירידה באינפלציה'
    assert not public_headline_complete(source,text+'…')
    assert not public_headline_complete(source+'...',text)
    assert not public_headline_complete(source,text+' אבל')


def test_unchanged_guidance_and_current_results():
    from news_event_timing import guidance_claim
    assert guidance_claim('Cadence Design Systems Raised Revenue Guidance As Physical AI Gains Traction')
    assert not reason('Cedar reports Q2 earnings','Cedar reports Q2 earnings on December 30')


def test_no_interpreted_stock_level():
    assert not inventory_print('EIA GASOLINE INVENTORIES ACTUAL 247 million barrels (PREVIOUS 246 million barrels)')
    assert not inventory_print('EIA DISTILLATE STOCKS ACTUAL 112M')
    assert inventory_print('EIA DISTILLATE STOCKS CHANGE ACTUAL 4.383M')


def test_receipt_needs_correct_sign_and_unit(monkeypatch):
    from news_publication_receipts import evidence, duplicate
    monkeypatch.setenv('TELEGRAM_CHAT_ID','-100123')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID','212')
    def receipt(t,shown):
        return evidence(dict(title=t, published_at='2026-12-30T15:30:00Z', provider='telegram_channels'),
                        shown,'macro_news',(),1)
    shown=inventory_copy(WIRE,'')
    a=receipt(WIRE,shown)
    assert a
    alias=WIRE.replace('-463K','−0.463M')
    assert duplicate(receipt(alias,inventory_copy(alias,'')),[a])
    for wrong in (shown.replace('ירידה','עלייה'),shown.replace('אלף','מיליון')):
        assert not receipt(WIRE,wrong)


def test_narrative_volume_roles():
    from news_inventory_print import narrative_inventory
    line = ("US gasoline stocks decreased by 813,000 barrels to 230 million barrels "
            "in the week ended September 1, the EIA reported, compared with analysts' "
            "expectations in a TestWire poll for a 1.8 million-barrel build.")
    assert narrative_inventory(line)==dict(series='gasoline',delta_barrels=-813000,
        level_barrels=230000000,reference_week='September 1',forecast_barrels=1800000,poll='TestWire')
    assert is_macro_story(dict(title=line))
    for change in ('rose to', 'may decrease by', 'decreased by about', 'were projected to fall by'):
        assert not narrative_inventory(line.replace('decreased by',change))
    assert not narrative_inventory(line.replace('barrels to','barrels per day to'))
    assert not narrative_inventory(line.replace('EIA','analyst'))
    assert not narrative_inventory(line+' A separate report disputes the estimates.')


def test_prose_and_wire_same_observation():
    prose = 'Gasoline stocks dropped by 463,000 barrels to 210 million barrels, the EIA said.'
    bundle = [item('p',prose),item('w',LINES[1])]
    selected, _ = run(*bundle)
    assert len(selected)==1
    assert not run(*bundle,receipts=selected)[0]
    assert not run(item('a',prose),item('b',prose.replace('210','211')))[0]
    assert not run(item('a',prose.replace('barrels,','barrels in the week ended July 5,')))[0]
    assert not run(item('a',prose.replace('barrels,','barrels in the week ended February 30,')))[0]


def test_narrative_comparison_before_attribution():
    from news_inventory_print import narrative_inventory
    t = ('Distillate stockpiles, which include diesel and heating oil, fell by 820,000 barrels '
         'to 90 million barrels, versus expectations for a 1 million-barrel drop, the EIA data showed.')
    parsed=narrative_inventory(t)
    assert parsed['series']=='distillate'
    assert parsed['level_barrels']==90000000 and parsed['delta_barrels']==-820000
    assert parsed['forecast_barrels']==-1000000 and parsed['poll'] is None
    assert len(run(item('a',t))[0])==1
    assert not narrative_inventory(t.replace('include','do not include'))


@pytest.mark.parametrize('day', ['February 30', 'August 1', 'September 4', 'October 12, 2025'])
def test_inventory_cannot_return_as_generic(day):
    from test_event_shadow import START, END
    from shadow_batch import select
    text = ('Distillate stockpiles, which include diesel and heating oil, fell by 1.2 million barrels '
            f'to 96 million barrels in the week ended {day}, versus expectations for a 700,000-barrel rise, '
            'the EIA data showed.')
    r = item('a',text)
    assert not select([r],cutoff=START,as_of=END)[0]
    assert not run(r)[0]
    assert not run(item('bundle',LINES[2],text))[0]
    assert run(item('b',text.replace(day,'September 2')))[0]


@pytest.mark.parametrize('period',['last week','in the week'])
def test_relative_week_not_an_invented_date(period):
    from news_inventory_print import narrative_inventory
    text=f'Gasoline inventories rose by 310,000 barrels {period} to 210 million barrels, EIA said.'
    record=narrative_inventory(text)
    assert record['reference_week'] is None
    assert record['delta_barrels']==310000 and record['level_barrels']==210000000
    assert not narrative_inventory(text.replace(', EIA', ' in the week ended March 21, EIA'))


def test_labeled_hubs_do_not_merge_national_totals():
    from news_inventory_print import narrative_inventory
    title='Crude stocks at the Cushing, Oklahoma, delivery hub fell by 39,000 barrels last week, EIA said.'
    other=title.replace('Cushing, Oklahoma','Gulf Coast, Texas')
    assert narrative_inventory(title)['series']=='cushing'
    assert narrative_inventory(other)['series']!='cushing'
    assert len(run(item('a',title),item('b',other),item('c',LINES[3]),item('d',LINES[0]))[0])==3


@pytest.mark.parametrize('when',['in the week ending Sep. 2','for the week ended Sep 2','last week'])
def test_after_level_period_and_unnamed_consensus(when):
    from news_inventory_print import narrative_inventory
    line = (f'Crude inventories rose by 330,000 barrels to 202 million barrels {when}, EIA said, '
            'compared with analysts’ expectations for a 100,000-barrel draw.')
    data = narrative_inventory(line)
    assert data['level_barrels']==202000000 and data['delta_barrels']==330000
    assert data['forecast_barrels']==-100000 and data['poll'] is None
    assert len(run(item('a',line))[0])==1
    assert not narrative_inventory(line.replace('EIA said','traders said'))
    assert not narrative_inventory(line.replace(' to 202',' last week to 202'))
