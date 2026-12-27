import json
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
import database
import news_quality
import news_pipeline
from news_events import yahoo_press_release as wire
from news_publication_gate import decide
from news_hourly_digest import queue_or_send
from test_news_editorial_resilience import feed, news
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

    item('Cadence Design Systems today raised revenue guidance as physical AI gains traction'),
    item(TITLE, source_facts_json='{"source_excerpt":"Cadence Design Systems today raised revenue guidance to $6 billion."}',headline_only=0),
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


@pytest.mark.parametrize('title, fresh', [
    ('On December 27, 2026, ' + TITLE, True),
    ('On October 26, 2026, ' + TITLE + ' Today', False),
    ('On December 27, 2026, ' + TITLE + ' Today', True),
    (TITLE.replace('Raised', 'on Dec. 27 raised'), True),
    (TITLE.replace('Raised', 'on Oct. 26 raised') + ' Today', False),
    (TITLE.replace('Raised', 'on December 28, 2026 raised'), False),
    (TITLE.replace('Guidance', 'Guidance on December 27, 2026'), True),
    (TITLE.replace('Guidance', 'Guidance on October 26, 2026'), False),
    (TITLE + ' Today', False),
    ('Today, ' + TITLE, True),
    ('Today we revisit how ' + TITLE, False),
    ('Today we revisit how ' + TITLE.replace('Raised', 'in October raised'), False),
    ('Today Analysts Explain Why ' + TITLE, False),
    ('On December 27, 2026, Analysts Reviewed Why ' + TITLE, False),
    ('Today, Nova (NOVA) Raised Revenue Guidance As Demand Grew', True),
    (TITLE.replace('Guidance', 'Guidance today'), True),
])
def test_event_time_at_queue(news, isolated, title, fresh):
    row = item(title, publisher='Reuters')
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                  HE, NOW, title=HE, tickers=('CDNS',))) == fresh


@pytest.mark.parametrize('summary', ['', 'A look at recent demand trends.'])
@pytest.mark.parametrize('valid', [True, False])
def test_wire_lookup_before_guidance_hold(feed, monkeypatch, valid, summary):
    _check_wire(feed, monkeypatch, valid, summary,
                'Cadence Design Systems today raised its full-year revenue guidance to $6 billion on higher demand.',
                valid)


@pytest.mark.parametrize('body, publish', [
    ('Cadence Design Systems (NASDAQ: OTHER) today raised revenue guidance to $6 billion.', False),
    ('Cadence Design Systems (NASDAQ: CDNS) today raised revenue guidance to $6 billion.', True),
    ('December 27, 2026 — Cadence Design Systems raised revenue guidance to $6 billion on October 26, 2026.', False),
    ('December 27, 2026 — Cadence Design Systems raised revenue guidance in October.', False),
    ('Cadence Bank today raised revenue guidance to $6 billion on higher demand.', False),
    ('Cadence Design Systems raised revenue guidance on October 26, 2026. This is a retrospective review.', False),
    ('Cadence Design Systems today lowered revenue guidance to $6 billion.', False),
    ('Cadence Design Systems today raised earnings guidance to $6 billion.', False),
    ('Cadence Design Systems raised revenue guidance. Today another issuer announced results.', False),
    ('Cadence Design Systems raised revenue guidance on October 26, 2026. Nova today raised revenue guidance.', False),
    ('Cadence Design Systems raised revenue guidance on December 27, 2026.', True),
    ('December 27, 2026 — Cadence Design Systems raises its revenue guidance to $6 billion.', True),
    ('October 26, 2026 — Cadence Design Systems raises its revenue guidance to $6 billion.', False),
    ('December 27, 2026 — Cadence Design Systems raised revenue guidance on October 26, 2026.', False),
    ('Cadence Design Systems today raised its revenue guidance. Nova last raised guidance in October.', True),
    ('Cadence today raised revenue guidance to $6 billion according to a spokesperson.', False),
])
def test_verified_body(feed, monkeypatch, body, publish):
    _check_wire(feed, monkeypatch, True, '', body, publish)


def _check_wire(feed, monkeypatch, valid, summary, paragraph, publish):
    url = 'https://finance.yahoo.com/news/issuer-release.html'
    row = dict(feed.item('yahoo_priority', url, 'CDNS'), publisher='Business Wire',
               title=TITLE, published_at='2026-12-27T02:06:53Z', source_excerpt=summary, age_hours=1, provider_tickers=['CDNS'])
    monkeypatch.setattr(news_pipeline, '_priority_tickers',
                        lambda *a: ([('CDNS', 'Cadence Design Systems')], {}, 'fixture'))
    monkeypatch.setattr('news_events.yahoo_metadata.fetch_news', lambda *a: [row])
    metadata = {'@type': 'NewsArticle', 'headline': TITLE if valid else 'Unrelated release',
                'provider': {'name': 'Business Wire'}, 'datePublished': row['published_at']}
    body = ('<script type="application/ld+json">' + json.dumps(metadata) + '</script>'
            f'<div data-testid="article-body"><p>{paragraph}</p></div>').encode()
    request = Mock(return_value=body)
    monkeypatch.setattr(wire.Transport, 'request', request)
    monkeypatch.setattr(wire, '_load', wire._load.__wrapped__)
    result = news_pipeline._fetch_yahoo_priority({}, feed.clock)['items'][0]
    request.assert_called_once_with(url)
    assert (result['source_kind'] == wire.SOURCE_KIND) == valid
    assert (decide(result, 'market_news').disposition in ('digest', 'direct')) == publish
    retained = dict(result, source_facts_json=json.dumps({'source_excerpt':result['source_excerpt']}))
    retained.pop('source_excerpt')
    assert (decide(retained, 'market_news').disposition in ('digest', 'direct')) == publish
    with database.get_db_connection() as conn:
        assert bool(queue_or_send(conn.cursor(), dict(retained, id=1, ticker='CDNS'),
                                  'market-news:1:v1', 'market_news', HE, NOW,
                                  title=HE, tickers=('CDNS',))) == publish


@pytest.mark.parametrize('separator', ['\u00a0', '\u2011', '\u2010', '\u202f', ' – '])
def test_unicode_physical_ai(separator):
    from news_copy_evidence import repair_wire_terms
    draft = {'title_he': 'ה-\u2066AI\u2069\u00a0הפיזיאליסי'}
    repair_wire_terms('Physical' + separator + 'AI gains traction', draft)
    assert draft['title_he'] == 'ה-\u2066AI\u2069\u00a0הפיזי'


@pytest.mark.parametrize('excerpt', [
    'Cadence Bank today raised revenue guidance to $6 billion.',
    'Cadence today lowered revenue guidance to $6 billion.',
    'Cadence today raised earnings guidance.',
    'Cadence raised revenue guidance in October. Demand improved today.',
])
def test_unrelated_summary_cannot_refresh_guidance(news, excerpt):
    row = item(source_facts_json=json.dumps({'source_excerpt': excerpt}))
    assert decide(row, 'market_news').disposition == 'hold'


def test_old_date_beats_wire_metadata_and_relative_time(news):
    row = item('On October 26, 2026, ' + TITLE + ' Today',
               source_kind='verified_wire_release', publisher='Business Wire')
    assert decide(row, 'market_news').disposition == 'hold'


def test_wire_label_alone_is_not_an_announcement(news):
    row = item(source_kind=wire.SOURCE_KIND, publisher='Business Wire')
    assert decide(row, 'market_news').disposition == 'hold'
