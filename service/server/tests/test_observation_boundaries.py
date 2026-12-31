'''Reconstructed incident shapes, not production records.'''
from pathlib import Path
import subprocess
import sys
import pytest
from news_publication_receipts import evidence, duplicate
from news_public_noise import public_noise_reason
from news_quality import translate_public_news
from news_analyst_routing import is_analyst_update
from test_news_single_pass import public


@pytest.mark.parametrize('buyer,goods', [('SK Hynix','ASML DUV scanners'),('River Group','Cedar AI chips')])
def test_purchase(monkeypatch,buyer,goods):
    monkeypatch.setenv('TELEGRAM_CHAT_ID','-10')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID','42')
    def receipt(t,d=31):
        return evidence(dict(title=t, provider='scanner_yahoo' if d==31 else 'yahoo_priority',
            published_at=f'2026-12-{d}T00:45:00Z'),t,'market_news',(), 'epoch')
    title=f'{buyer} to buy an estimated €6.53 billion of {goods} through 2028'
    other=title.replace('buy','acquire').replace(' of',' (~$6.94 billion) of')
    orig=receipt(title,30)
    assert orig and duplicate(receipt(other),[orig])
    for changed in (other.replace('6.53','7.10'),title.replace('2028','2029'),
                    title.replace('€','$'), title.replace(buyer,'Orion'),title.replace('an estimated ','')):
        new=receipt(changed)
        assert new and not duplicate(new,[orig])


@pytest.mark.parametrize('title,hold',[
    ('Applied Digital Is the Real Winner in CoreWeave’s Takeover Talk. Here’s the $11 Billion Reason',True),
    ('Who benefits from takeover speculation at Canyon?',True),
    ('Canyon confirmed preliminary negotiations with Alpine',False),
    ('Lake enters acquisition talks with Pine for $3 billion',False),
    ('Maple reported Q2 earnings on August 4, 2026',True),
    ('Harbor reported Q2 earnings on December 31, 2026',False),
    ('On October 26, 2026, Nova (NOVA) Raised Revenue Guidance As Demand Grew',True),
    ('Today, Nova (NOVA) Raised Revenue Guidance As Demand Grew',False)])
def test_context(title,hold):
    row=dict(title=title,provider='yahoo_priority',published_at='2026-12-31T09:00:00Z')
    if 'Winner' in title:
        row['source_excerpt']='Applied Digital has $11 billion of leases over 15 years. A takeover might happen.'
    assert bool(public_noise_reason(row)) == hold


@pytest.mark.parametrize('title,terms',[
    ('River Bank annualized net charge-off rate was 2.3%, delinquency rate was 3.1%',
     ['שיעור מחיקות החוב נטו במונחים שנתיים 2.3%', 'שיעור הפיגורים 3.1%']),
    ('Lake Bank net charge off rate is 0.4%',['מחיקות החוב נטו 0.4%']),
    ('Cedar (CED) Upgraded to Buy on the Equity Rank',['Equity Rank','CED'])])
def test_translation(public,monkeypatch,title,terms):
    import scanner_engine
    monkeypatch.setattr(scanner_engine,'_ollama_json',lambda *a,**kw: pytest.fail('model call'))
    assert not is_analyst_update(title)
    result=translate_public_news(dict(public,title=title,publisher='Market Bulletin',
                                     provider='yahoo_priority',scope='universe'),explain=True)
    assert all(t in result.get('title_he','') for t in terms),result
    assert is_analyst_update('North Bank upgrades Cedar to Buy from Hold')


def test_offline_worker():
    child='''import sys
sys.path.insert(0,sys.argv[1])
from capture_public_shadow import isolate
isolate()
for event in ('socket.connect','subprocess.Popen','sqlite3.connect','os.system','open'):
    try:
        sys.audit(event,'sentinel','wb',1)
    except RuntimeError:
        continue
    raise AssertionError(event)
'''
    subprocess.run([sys.executable,'-I','-B','-c',child,str(Path(__file__).parent.resolve())],check=True)


def test_negation():
    row=dict(title='Who benefits from takeover speculation at Canyon?',
             source_excerpt='There are no confirmed talks between the companies.')
    assert public_noise_reason(row)=='public_news_speculative_deal_opinion'


def test_observation_receipts():
    import json
    rows=[dict(title='Canada CPI YOY ACTUAL 2.8% (FORECAST 2.5%, PREVIOUS 2.7%)',excerpt='',
               provider=provider, published='2026-09-02T09:00:00Z',
               received='2026-09-02T09:'+stamp+'Z', key=provider)
          for provider,stamp in [('bea','00:10'),('bbc_business','00:20'),('eia','01:31')]]
    report=json.loads(subprocess.check_output([sys.executable,'-I','-B',
        str(Path(__file__).with_name('score_public_shadow.py')),'--predict'],input=json.dumps(rows).encode()))
    assert report['bea']['within90'] and not report['bbc_business']['within90']
    assert report['eia']['reject']=='outside_or_unknown_window'
