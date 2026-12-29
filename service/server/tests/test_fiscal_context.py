import json
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
import news_quality
import scanner_engine
from news_publication_gate import decide
from news_public_noise import public_noise_reason
from news_hourly_digest import queue_or_send
from test_news_editorial_resilience import news, feed
from test_sec_intelligence import isolated

TITLE = "Intel's Data Center Sales Jumped 78%, but Its Forecast Points Lower"
HE = 'מכירות מרכזי הנתונים של Intel זינקו ב־78%, אך התחזית מצביעה על ירידה'
NOW = datetime(2026, 12, 28, 23, 30, tzinfo=timezone.utc)
OTHER = 'Nova Cloud revenue climbed 18%, while its outlook signals slower growth'
CONTEXT = ('In Q3 2026, Nova Cloud revenue climbed 18% year over year, '
           'but its Q4 total revenue forecast points lower.')
GOOD = 'ברבעון השלישי של 2026 הכנסות Nova Cloud עלו ב־18% לעומת הרבעון המקביל אשתקד, אך תחזית ההכנסות הכוללות לרבעון הרביעי מצביעה על ירידה'


def item(title=TITLE, excerpt='', **kw):
    return dict(dict(id=1, scope='universe', provider='yahoo_priority', ticker='INTC',
                     title=title, publisher='GuruFocus.com', published_at='2026-12-28T20:37:27Z',
                     source_kind='headline_summary' if excerpt else 'headline_metadata',
                     headline_only=int(not excerpt), source_facts_json=json.dumps({'source_excerpt': excerpt})), **kw)


def test_headline_only_held_before_delivery(news, isolated):
    row = item()
    with isolated() as conn:
        assert not queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news', HE,
                                 NOW, title=HE, tickers=('INTC',))
    assert decide(row, 'market_news').reason == 'public_news_unanchored_financial_recap'


@pytest.mark.parametrize('title', [TITLE, OTHER,
    'Aster gross profit fell 7% but the forecast looks brighter',
    'River earnings per share rose by 3.5%, yet its Q2 guidance points lower',
    'Beacon operating income dropped 11% as management sees a rebound',
])
def test_undated(title):
    assert public_noise_reason(item(title, ticker='', provider='scanner_yahoo')) == 'public_news_unanchored_financial_recap'


@pytest.mark.parametrize('title', [
    'Aster today reported sales rose 7%, but its outlook points lower',
    'Nova reports Q3 earnings up 9%, issues Q4 outlook',
    'River sales jumped 5% but it raises its outlook today',
    'Beacon shares fell 11% as analysts cut their forecasts',
    'Acme wins a supply agreement after revenue rose 10%',
    'Nova forecasts sales will rise 18% next year',
    'US retail sales rose 1% as economists updated forecasts',
    'Italo-Japanese auto parts supplier Marelli: US bankruptcy court confirms chapter 11 restructuring plan|FJ',
])
def test_adjacent(title):
    assert not public_noise_reason(item(title, ticker=''))


@pytest.mark.parametrize('excerpt', [
    'Published today. ' + CONTEXT,
    CONTEXT.replace('Nova Cloud', 'Another Nova Cloud'),
    CONTEXT.replace('18%', '19%'),
    CONTEXT.replace('climbed', 'fell'),
    'Today, unrelated news was announced. An analyst forecasts Q3 2026 growth.',
])
def test_unrelated_date_and_amount(excerpt):
    assert public_noise_reason(item(OTHER, excerpt)) == 'public_news_unanchored_financial_recap'


@pytest.mark.parametrize('bad', [
    GOOD.replace('2026', '2025'),
    GOOD.replace('השלישי', 'הרביעי'),
    GOOD.replace('הרביעי', 'השלישי'),
    GOOD.replace('הכוללות', 'המגזר'),
    GOOD.replace('18%', '8%'),
    GOOD.replace('לעומת הרבעון המקביל אשתקד', 'לעומת הרבעון הקודם'),
])
def test_period_and_basis_survive(bad):
    from news_copy_evidence import copy_feedback
    assert copy_feedback(OTHER, CONTEXT, bad)
    assert not copy_feedback(OTHER, CONTEXT, GOOD)


def test_public_repair_and_retained(news, monkeypatch):
    from news_public_facts import message_reason
    row = item(OTHER, CONTEXT, ticker='NOVA', verified_tickers_json='["NOVA"]')
    assert not public_noise_reason(row)
    bad = 'הכנסות Nova Cloud עלו ב־18%, אולם התחזית מצביעה על ירידה'
    model = Mock(side_effect=[dict(title_he=text, summary_he='', interpretation_he='') for text in (bad, GOOD)])
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    monkeypatch.setattr(news_quality, '_public_duplicate', Mock(return_value=0))
    draft = news_quality.translate_public_news(row, explain=True)
    assert draft['title_he'] == GOOD
    assert model.call_count == 2 and news_quality._public_duplicate.call_count == 1
    assert message_reason(row, bad)
    assert not message_reason(row, GOOD)


def test_freshness_distinct_from_coverage():
    row = item('Nova Q1 2026 sales rose 7%, but the Q2 outlook points lower', ticker='NOVA')
    assert not public_noise_reason(row)
    assert not public_noise_reason(item(OTHER, 'In Q2 2026 Nova Cloud revenue climbed 18% year over year.'))
    assert public_noise_reason(item(OTHER, CONTEXT, source_excerpt=CONTEXT.replace('Q3', 'Q1')))
    assert public_noise_reason(item(OTHER, provider='telegram_channels', scope='market'))


def test_no_inferred_recency_or_comparison_basis():
    from news_copy_evidence import copy_feedback
    assert copy_feedback(OTHER, CONTEXT, 'היום ' + GOOD)
    assert copy_feedback(OTHER, CONTEXT.replace(' year over year', ''), GOOD)
    assert not public_noise_reason(item(OTHER, 'Nova Cloud today reported Q3 2026 revenue climbed 18%.'))


def test_disclosed_quarter_cannot_jump_between_scopes():
    from news_copy_evidence import copy_feedback
    assert copy_feedback(OTHER, CONTEXT, GOOD.replace('השלישי', 'הרביעי').replace('לרבעון הרביעי', 'לרבעון השלישי'))
    assert copy_feedback(OTHER, CONTEXT, GOOD.replace('הכוללות', 'של חטיבת הענן'))
    assert not public_noise_reason(item('Nova FY2025 revenue climbed 10% while guidance points lower'))


@pytest.mark.parametrize('body,held', [
    ('Nova Cloud today reported Q3 2026 revenue climbed 18% year over year.', False),
    ('Other Corp today reported Q3 2026 revenue climbed 18% year over year.', True),
])
def test_wire_ingestion_before_hold(feed, monkeypatch, body, held):
    import news_pipeline
    from news_events import yahoo_press_release as wire
    url = 'https://finance.yahoo.com/news/quarterly-results.html'
    source = dict(feed.item('yahoo_priority', url, 'NOVA'), publisher='Business Wire',
                  title=OTHER, published_at='2026-12-27T02:06:53Z', source_excerpt='See results.',
                  age_hours=1, provider_tickers=['NOVA'])
    monkeypatch.setattr(news_pipeline, '_priority_tickers', lambda *args: ([('NOVA', 'Nova Cloud')], {}, 'fixture'))
    monkeypatch.setattr('news_events.yahoo_metadata.fetch_news', lambda *args: [source])
    metadata = {'@type': 'NewsArticle', 'headline': OTHER, 'provider': {'name': 'Business Wire'},
                'datePublished': source['published_at']}
    page = ('<script type="application/ld+json">' + json.dumps(metadata) + '</script>'
            f'<div data-testid="article-body"><p>{body}</p></div>').encode()
    fetch = Mock(return_value=page)
    monkeypatch.setattr(wire.Transport, 'request', fetch)
    monkeypatch.setattr(wire, '_load', wire._load.__wrapped__)
    result = news_pipeline._fetch_yahoo_priority({}, feed.clock)['items'][0]
    fetch.assert_called_once_with(url)
    assert result['source_kind'] == wire.SOURCE_KIND
    assert bool(public_noise_reason(result)) == held
    result['source_facts_json'] = json.dumps({'source_excerpt': result.pop('source_excerpt')})
    assert bool(public_noise_reason(result)) == held


def test_optional_year_and_contradictory_period(news):
    from news_copy_evidence import copy_feedback
    title = 'Nova Q3 revenue climbed 18%, while its outlook signals slower growth'
    body = 'Nova Q3 2026 revenue climbed 18% year over year.'
    assert not public_noise_reason(item(title, body))
    assert not public_noise_reason(item(title.replace('Q3', 'Q3 2026'), body.replace(' 2026', '')))
    assert public_noise_reason(item(title, body.replace('Q3', 'Q2')))
    assert public_noise_reason(item(title.replace('Q3', 'Q3 2025'), body))
    assert copy_feedback(title, body, GOOD.replace('2026', ''))
    assert not copy_feedback(title, body, 'ברבעון השלישי של 2026 הכנסות Nova עלו ב־18% לעומת אשתקד, אך התחזית מצביעה על האטה')


@pytest.mark.parametrize('source,he', [('climbed', 'עלו'), ('dropped', 'ירדו')])
def test_direction(source, he):
    from news_public_facts import message_reason
    row = item(OTHER.replace('climbed', source), CONTEXT.replace('climbed', source))
    assert not message_reason(row, GOOD.replace('עלו', he))
    assert message_reason(row, GOOD.replace('עלו', 'ירדו' if he == 'עלו' else 'עלו'))
