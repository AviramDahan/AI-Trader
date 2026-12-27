from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
import news_quality
from news_publication_gate import decide
from news_hourly_digest import queue_or_send
from test_news_editorial_resilience import news
from test_sec_intelligence import isolated

TITLE = 'Cadence Design Systems (CDNS) Raised Revenue Guidance As Physical AI Gains Traction'
HE = 'Cadence Design Systems (CDNS) העלתה את תחזית ההכנסות בעוד ה-AI הפיזיאליסי משיג תאוצה'
NOW = datetime(2026, 12, 27, 4, 24, 30, tzinfo=timezone.utc)


def item(title=TITLE, **kw):
    return dict(dict(id=1, ticker='CDNS', scope='universe', title=title, provider='yahoo_priority',
                     publisher='Simply Wall St.', source_kind='headline_metadata', headline_only=1,
                     url='https://finance.yahoo.com/technology/ai/articles/cadence-design-systems-cdns-raised-020653297.html',
                     published_at='2026-12-27T02:06:53Z', source_facts_json='{"source_excerpt":""}'), **kw)


def test_recap_not_queued(news, isolated):
    with isolated() as conn:
        assert not queue_or_send(conn.cursor(), item(), 'market-news:1:v1', 'market_news', HE,
                                 NOW, title=HE, tickers=('CDNS',))


@pytest.mark.parametrize('title', [TITLE, 'Nova Lifted Its Full-Year Sales Outlook Amid Strong Demand',
                                   'Acme Lowered Earnings Forecast After Demand Slowed'])
def test_recap(news, title):
    decision = decide(item(title, url='https://finance.yahoo.com/news/other.html'), 'market_news')
    assert decision.disposition == 'hold', decision
    assert decision.reason == 'public_news_guidance_recap_without_new_release'


@pytest.mark.parametrize('row', [
    item('Cadence Design Systems raises revenue guidance to $6 billion as physical AI gains traction'),
    item(TITLE, source_kind='verified_wire_release', publisher='Business Wire'),
    item('Cadence Design Systems today raised revenue guidance as physical AI gains traction'),
    item(TITLE, source_facts_json='{"source_excerpt":"Cadence today raised revenue guidance to $6 billion."}',headline_only=0),
])
def test_current_or_verified(news, row):
    assert decide(row,'market_news').disposition in ('direct','digest')


def test_translation(news, monkeypatch):
    monkeypatch.setattr(news_quality,'news_call',Mock(return_value=dict(title_he=HE,summary_he='',interpretation_he='')))
    monkeypatch.setattr(news_quality,'_public_duplicate',lambda *a:0)
    assert news_quality.analyze_one(item())['title_he'] == HE.replace('פיזיאליסי','פיזי')


@pytest.mark.parametrize('source, before, after', [
    ('Physical AI gains traction', 'AI פיזיאליסי', 'AI פיזי'),
    ('Physical-AI adoption', 'ה-AI הפיזי', 'ה-AI הפיזי'),
    ('New AI model', 'AI פיזיאליסי', 'AI פיזיאליסי'),
])
def test_source_bound_terms(source, before, after):
    from news_copy_evidence import repair_wire_terms
    draft = dict(title_he=before)
    repair_wire_terms(source, draft)
    assert draft['title_he'] == after


def test_unrelated_has_in_trend_is_not_a_release(news):
    row = item('Acme Raised Revenue Guidance As Demand Has Recovered', provider='scanner_yahoo')
    assert decide(row, 'market_news').disposition == 'hold'
