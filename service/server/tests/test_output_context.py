from unittest.mock import Mock

import pytest
import scanner_engine
from news_public_noise import public_noise_reason
from news_quality import translate_public_news
from news_hourly_digest import _route
from news_output_series import output_copy
from test_news_single_pass import public

VIEW = 'Altria Group (MO) Dividend Raise And Deal Talk Put Valuation Back In Focus'
NATIONAL = 'Finland: Working day adjusted output of the national economy grew by 0.4% in November 2026 year-on-year'


@pytest.mark.parametrize('title,words', [
    (NATIONAL,['Finland','תפוקת המשק','ימי העבודה','0.4%', 'נובמבר 2026','אשתקד']),
    ('Spain GDP YoY March 2025 actual +2.10%', ['Spain','התוצר המקומי הגולמי','מרץ 2025','2.10%']),
    ('Japan industrial production fell by 0.7% MoM in May', ['הייצור התעשייתי','ירידה','0.7%','הקודם']),
    ('Canada: seasonally adjusted national economy output -0.1% in October YoY',
     ['תפוקת המשק','בניכוי עונתיות','ירידה','0.1%','אוקטובר']),
    ('Output of the national economy grew 1% YoY January', ['תפוקת המשק','1%','ינואר']),
])
def test_output_wire(public, monkeypatch, title,words):
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID','212')
    monkeypatch.setattr(scanner_engine,'_ollama_json',Mock(side_effect=AssertionError))
    row=dict(public, title=title, provider='telegram_channels')
    result=translate_public_news(row,explain=True)['title_he']
    assert all(word in result for word in words),result
    assert _route(row,'market_news',result)=='macro_news'
    assert sum(term in result for term in ['תפוקת המשק','התוצר המקומי הגולמי','הייצור התעשייתי'])==1
    if 'adjusted' not in title: assert 'בניכוי' not in result


@pytest.mark.parametrize('title',[
    NATIONAL.replace('grew by','fell by').replace('0.4%','+0.4%'),
    NATIONAL.replace('Finland:', 'Finland Motors:'),
    NATIONAL.replace('year-on-year',''), NATIONAL.replace(' in November 2026',''),
    NATIONAL.replace('in November','MoM in November'),
    NATIONAL.replace('economy','economy forecast'),
    'GDP YoY actual 0.4% (forecast 0.2%, previous 0.3%)',
])
def test_unresolved(title):
    assert not output_copy(dict(title=title,source_excerpt=''))
    assert not output_copy(dict(title=NATIONAL,source_excerpt='A revised release contradicts the headline.'))


@pytest.mark.parametrize('title,body',[
    (VIEW,'A dividend increase and a proposed joint bid are in focus.'),
    ('Cedar Fair Value After Proposed Merger','The offer was submitted last month.'),
    ('Orchid Dividend Hike And Buyout Offer Bring Valuation Into Focus',''),
    ('Maple Valuation After Takeover Proposal','Other today announces a new offer.'),
    ('Maple Valuation After Takeover Proposal','Today we review the August bid.'),
    ('Is Cedar Undervalued After Its Dividend Cut?', 'The company declared a lower payout last year.'),
])
def test_recap(title,body):
    row=dict(title=title,source_excerpt=body,provider='yahoo_priority',published_at='2026-12-30T08:00:00Z')
    assert public_noise_reason(row)=='public_news_valuation_without_new_action'


@pytest.mark.parametrize('title,body',[
    ('Maple rejects takeover bid as valuation concerns mount',''),
    ('Maple announces a new dividend and valuation review',''),
    ('Maple Valuation After Takeover Proposal','Maple today rejects the offer.'),
    ('Maple raises revenue guidance today',''),
    ('Maple acquisition proposal goes to a vote',''),
    ('Cedar reports quarterly sales growth',''),
])
def test_genuine(title,body):
    assert public_noise_reason(dict(title=title,source_excerpt=body,provider='scanner_yahoo'))!='public_news_valuation_without_new_action'


@pytest.mark.parametrize('title,body,hold', [
 ('Maple rejects $2 billion takeover bid over valuation concerns','',False),
 ('Cedar submits a revised £3.7bn takeover proposal after valuation review','',False),
 ('Maple Valuation After Takeover Proposal','Maple today rejected the offer.',False),
 ('Maple Valuation After Takeover Proposal','Maple today raises its dividend.',True),
 ('Cedar Dividend Raise Brings Valuation Into Focus','Cedar today submitted a new bid.',True),
 ('Cedar Dividend Raise Brings Valuation Into Focus','Cedar today declared a quarterly dividend.',False),
 ('Cedar Dividend Raise Brings Valuation Into Focus','Cedar raised its dividend in August.',True),
])
def test_match_action(title,body,hold):
    reason=public_noise_reason(dict(title=title,source_excerpt=body,provider='scanner_yahoo'))
    assert (reason=='public_news_valuation_without_new_action')==hold
