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
    ('Today, ' + TITLE.replace('(CDNS)', '(CBOE)'), False),
    ('Today we revisit how ' + TITLE, False),
    ('Today we revisit how ' + TITLE.replace('Raised', 'in October raised'), False),
    ('Today Analysts Explain Why ' + TITLE, False),
    ('On December 27, 2026, Analysts Reviewed Why ' + TITLE, False),
    ('Today, Nova (NOVA) Raised Revenue Guidance As Demand Grew', True),
    (TITLE.replace('Guidance', 'Guidance today'), True),
])
def test_event_time_at_queue(news, isolated, title, fresh):
    row = item(title, publisher='Reuters', ticker='NOVA' if '(NOVA)' in title else 'CDNS')
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                  HE, NOW, title=HE, tickers=(row['ticker'],))) == fresh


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
    ('December 27, 2026 - Cadence Design Systems raised revenue guidance two months ago.', False),
    ('December 27, 2026 - Cadence Design Systems raised revenue guidance October 26, 2026.', False),
    ('December 27, 2026 - Cadence Design Systems raised revenue guidance to $6 billion.', False),
    ('December 27, 2026 - Cadence Design Systems raised revenue guidance to $6 billion two months ago.', False),
    ('Cadence Design Systems today raised revenue guidance to $6 billion October 26, 2026.', False),
    ('Cadence Design Systems today raised revenue guidance to $6 billion, compared with $5 billion on October 26, 2026.', True),
    ('Cadence Design Systems today raised revenue guidance to $6 billion. The previous estimate was issued two months ago.', True),
    ('Cadence Design Systems raised revenue guidance two months ago. Today the company released a product.', False),
    ('Cadence Design Systems raised revenue guidance to $6 billion on December 27, 2026.', True),
    ('On December 27, 2026, Cadence Design Systems raised revenue guidance to $6 billion.', True),
    ('On October 26, 2026, Cadence Design Systems raised revenue guidance to $6 billion.', False),
    ('December 27, 2026 - Cadence Design Systems raised revenue guidance to $6 billion, compared with $5 billion today.', False),
    ('Cadence Design Systems today raised revenue guidance from $5 billion to $6 billion, versus $4 billion in October.', True),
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


@pytest.mark.parametrize('body_symbol', [' (NASDAQ: CBOE)', ''])
def test_headline_symbol_conflicts_with_record(feed, monkeypatch, body_symbol):
    body = f'Cadence Design Systems{body_symbol} today raised its revenue guidance to $6 billion.'
    _check_wire(feed, monkeypatch, True, '', body, False, TITLE.replace('(CDNS)', '(CBOE)'))


def _check_wire(feed, monkeypatch, valid, summary, paragraph, publish, title=TITLE):
    url = 'https://finance.yahoo.com/news/issuer-release.html'
    row = dict(feed.item('yahoo_priority', url, 'CDNS'), publisher='Business Wire',
               title=title, published_at='2026-12-27T02:06:53Z', source_excerpt=summary, age_hours=1, provider_tickers=['CDNS'])
    monkeypatch.setattr(news_pipeline, '_priority_tickers',
                        lambda *a: ([('CDNS', 'Cadence Design Systems')], {}, 'fixture'))
    monkeypatch.setattr('news_events.yahoo_metadata.fetch_news', lambda *a: [row])
    metadata = {'@type': 'NewsArticle', 'headline': title if valid else 'Unrelated release',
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


@pytest.mark.parametrize('ticker, title_symbol, body_symbol, expected', [
    ('CBOE', 'CDNS', 'CDNS', False),
    ('CDNS', 'CBOE', 'CBOE', False),
    ('CDNS', 'CDNS', 'CBOE', False),
    ('CDNS', 'CDNS', 'CDNS', True),
])
def test_record_symbol_consistency(news, isolated, ticker, title_symbol, body_symbol, expected):
    lead = f'Cadence Design Systems (NASDAQ: {body_symbol}) today raised revenue guidance to $6 billion.'
    row = item(TITLE.replace('(CDNS)', f'({title_symbol})'), ticker=ticker, publisher='Business Wire',
               source_kind=wire.SOURCE_KIND, source_facts_json=json.dumps({'source_excerpt':lead}))
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                  HE, NOW, title=HE, tickers=(ticker,))) == expected


@pytest.mark.parametrize('lead, allowed', [
    ('Cadence Design Systems (NASDAQ: CBOE) today raised revenue guidance to $6 billion.', False),
    ('Cadence Design Systems raised revenue guidance two months ago.', False),
    ('Cadence Design Systems raised revenue guidance on October 26, 2026.', False),
    ('Cadence Bank today raised revenue guidance to $6 billion.', False),
    ('Cadence Design Systems today lowered revenue guidance to $6 billion.', False),
    ('Cadence Design Systems today raised earnings guidance to $6 billion.', False),
    ('Cadence Design Systems today reported results. Revenue guidance was raised in October.', False),
    ('Cadence Design Systems (NASDAQ: CDNS) today raised revenue guidance to $6 billion.', True),
    ('Cadence Design Systems today raised revenue guidance to $6 billion, compared with $5 billion on October 26, 2026.', True),
    ('Cadence Design Systems raised revenue guidance on December 27, 2026. The previous outlook was issued in October.', True),
])
def test_secondary_fresh_title_checks_lead_before_queue(news, isolated, lead, allowed):
    row = item('Today, ' + TITLE, publisher='Reuters', source_kind='headline_summary',
               source_facts_json=json.dumps({'source_excerpt': lead}))
    for source in (row, dict(row, source_excerpt=lead, provider='scanner_yahoo')):
        assert (decide(source, 'market_news').disposition in ('direct', 'digest')) == allowed
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                  HE, NOW, title=HE, tickers=('CDNS',))) == allowed


@pytest.mark.parametrize('direct', ['', 'Cadence Design Systems today raised revenue guidance.'])
def test_secondary_direct_excerpt_cannot_mask_retained_conflict(news, direct):
    row = item('Today, ' + TITLE, source_excerpt=direct, source_facts_json=json.dumps({
        'source_excerpt': 'Cadence Design Systems raised revenue guidance two months ago.'}))
    assert decide(row, 'market_news').disposition == 'hold'


def _headline(value):
    return 'Today, ' + TITLE.replace('Guidance As', f'Guidance{value} As')


@pytest.mark.parametrize('value', ['', ' to $6 Billion', ' to a range of $5.9 billion to $6.1 billion',
                                   ' to $5.9–$6.1 billion', ' to $6 billion, up from $5 billion'])
@pytest.mark.parametrize('body', [
    'Cadence Design Systems raised revenue guidance two months ago.',
    'Cadence Design Systems (NASDAQ: CBOE) today lowered revenue guidance to $6 billion.',
    'Cadence Bank today raised revenue guidance as demand grew.',
    'Cadence Design Systems raised revenue guidance to $6 billion on October 26, 2026.',
])
def test_amount_cannot_hide_contradiction(news, value, body):
    for wire_source in (False, True):
        row = item(_headline(value), publisher='Business Wire' if wire_source else 'Reuters',
                   source_kind=wire.SOURCE_KIND if wire_source else 'headline_summary')
        for key in ('source_excerpt', 'source_facts_json'):
            row[key] = body if key == 'source_excerpt' else json.dumps({'source_excerpt': body})
            assert decide(row, 'market_news').disposition == 'hold'
            row.pop(key)


@pytest.mark.parametrize('amount, tail, publish', [
    (' to $6 Billion', 'raised revenue guidance two months ago.', False),
    (' to $6 Billion', '(NASDAQ: CBOE) today lowered revenue guidance to $6 billion.', False),
    ('', 'today raised revenue guidance as physical AI gains traction.', True),
    (' to $6 Billion', 'today raised revenue guidance to $6 billion as demand grew.', True),
    ('', 'today raised its full-year revenue guidance to a range of $5.9 billion to $6.1 billion.', True),
    (' to $6 Billion', 'today raised revenue guidance to $6 billion, up from $5.8 billion.', True),
    (' to $6 Billion', 'today raised revenue guidance to $7 billion as demand grew.', False),
    (' to $6 Billion', 'today raised revenue guidance to $6 billion, down from $7 billion.', False),
    (' to $6 Billion', 'raised revenue guidance to $6 billion as demand grew today.', False),
    (' to $5.9–$6.1 billion', 'today raised revenue guidance to $5.9 billion to $6.1 billion, up from $5 billion.', True),
    (' to $6 Billion', 'today raised revenue guidance to $6 billion, compared with $5 billion in October.', True),
])
def test_amount_and_reason_at_queue(news, isolated, amount, tail, publish):
    title = _headline(amount)
    body = 'Cadence Design Systems ' + tail
    for publisher, kind in [('Reuters','headline_summary'), ('Business Wire',wire.SOURCE_KIND)]:
        row = item(title, publisher=publisher, source_kind=kind,
                   source_facts_json=json.dumps({'source_excerpt': body}))
        assert (decide(row, 'market_news').disposition in ('direct', 'digest')) == publish
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                  HE, NOW, title=HE, tickers=('CDNS',))) == publish


@pytest.mark.parametrize('body, allowed', [
    ('Cadence Design Systems today raised revenue guidance to $6 billion as demand grew.', True),
    ('Cadence Design Systems raised revenue guidance two months ago.', False),
    ('Cadence Design Systems (NASDAQ: CBOE) today lowered revenue guidance to $6 billion.', False),
])
def test_amount_wire_ingress(feed, monkeypatch, body, allowed):
    _check_wire(feed, monkeypatch, True, '', body, allowed, _headline(' to $6 Billion'))

_WIRE_PREFIX = 'SAN JOSE, Calif.--(BUSINESS WIRE)--'
_ISSUER = 'Cadence Design Systems, Inc. (NASDAQ: CDNS) '


@pytest.mark.parametrize('verb', ['Raises', 'Raised'])
@pytest.mark.parametrize('terms', ['', ' to $6 Billion'])
@pytest.mark.parametrize('intro', ['', 'Today, ', 'On October 26, 2026, '])
def test_claim_grid(news, verb, terms, intro):
    title = intro + TITLE.replace('Raised', verb).replace('Guidance', 'Guidance' + terms)
    valid = 'Cadence Design Systems today raised revenue guidance to $6 billion from $5 billion.'
    for publisher, kind in [('Reuters', 'headline_summary'), ('Business Wire', wire.SOURCE_KIND)]:
        for lead, matches in [
            (valid, True),
            (valid.replace('today', 'on October 26, 2026'), False),
            (valid.replace('today', '(NASDAQ: CBOE) today'), False),
            (valid.replace('raised', 'lowered').replace('from $5', 'from $7'), False),
            (valid.replace('revenue', 'earnings'), False),
            (valid.replace('from $5', 'from $7'), False),
        ]:
            row = item(title, publisher=publisher, source_kind=kind, source_excerpt=lead)
            allowed = matches and not intro.startswith('On October')
            assert (decide(row, 'market_news').disposition in ('digest', 'direct')) == allowed, row


@pytest.mark.parametrize('body, allowed', [
    ('Cadence Design Systems (NASDAQ: CBOE) lowered revenue guidance in October.', False),
    ('Cadence Design Systems lowered revenue guidance to $5 billion on October 26, 2026.', False),
    ('Cadence Design Systems today raised revenue guidance to $6 billion from $5 billion.', True),
    ('Cadence Design Systems today raised revenue guidance to $6 billion from $5 billion on October 26, 2026.', False),
    ('Cadence Design Systems today raised revenue guidance to $6 billion, compared with $5 billion in October.', True),
])
def test_present_queue(news, isolated, body, allowed):
    title = _headline(' to $6 Billion').replace('Raised', 'Raises')
    row = item(title, publisher='Reuters', source_facts_json=json.dumps({'source_excerpt': body}))
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                  HE, NOW, title=HE, tickers=('CDNS',))) == allowed


@pytest.mark.parametrize('body, allowed', [
    (_WIRE_PREFIX + _ISSUER + 'today raised its full-year revenue guidance to $6 billion, up from $5 billion.', True),
    (_WIRE_PREFIX + _ISSUER.replace('CDNS', 'CBOE') + 'today raised revenue guidance.', False),
    (_WIRE_PREFIX + _ISSUER + 'raised revenue guidance on October 26, 2026.', False),
    (_WIRE_PREFIX + _ISSUER + 'raised revenue guidance two months ago.', False),
    ('Cadence Design Systems today raised its full-year revenue guidance to $6 billion from $5 billion.', True),
    ('Cadence Design Systems today raised its full-year revenue guidance to between $5.9 billion and $6.1 billion.', True),
    ('Cadence Design Systems today raised revenue guidance to between $6 billion and $5 billion.', False),
])
def test_release_lead(feed, monkeypatch, body, allowed):
    _check_wire(feed, monkeypatch, True, '', body, allowed)


@pytest.mark.parametrize('prefix, body, allowed', [
    ('', '', True),
    ('Today, ', '', False),
    ('On December 27, 2026, ', '', False),
    ('', 'Cadence Design Systems lowered revenue guidance to $4 billion.', False),
    ('', 'Cadence Design Systems raises revenue guidance on October 26, 2026.', False),
    ('', 'Cadence Design Systems (CBOE) raises revenue guidance.', False),
])
def test_short_announcement_without_clock(news, prefix, body, allowed):
    title = prefix + 'Cadence Design Systems (CDNS) raises revenue guidance to $6 billion'
    row = item(title, published_at=None, source_excerpt=body)
    assert (decide(row, 'market_news').disposition in ('direct', 'digest')) == allowed


_FY_TITLE = 'Cadence Design Systems (CDNS) Raises FY2026 Revenue Guidance to $6 Billion'
_FY_LEAD = 'Cadence Design Systems (NASDAQ: CDNS) today raised its fiscal 2026 revenue guidance to $6 billion from $5 billion.'


@pytest.mark.parametrize('phrase', [
    'today announced that it raised', 'announced today that it raised', 'today said it raised',
    'today announced that it has raised', "announced today that it's raised",
    'announced today that it’s raised',
])
def test_issuer_statement(feed, monkeypatch, phrase):
    body = _WIRE_PREFIX + _ISSUER + phrase + ' its full-year revenue guidance to $6 billion from $5 billion.'
    _check_wire(feed, monkeypatch, True, '', body, True, _FY_TITLE.replace('FY2026', 'Full-Year'))


@pytest.mark.parametrize('period', ['FY2026', 'FY 2026', 'fiscal 2026', 'fiscal year 2026'])
def test_fiscal_event_time(news, isolated, period):
    title = _FY_TITLE.replace('FY2026', period)
    for headline, lead, allowed in [
        (title, _FY_LEAD, True),
        (_FY_TITLE, _FY_LEAD.replace('fiscal 2026', period), True),
        (title, _FY_LEAD.replace('today', 'on October 26, 2026'), False),
        (title, _FY_LEAD.replace('2026', '2027'), False),
        (title, _FY_LEAD.replace('today raised', 'announced today that it raised on October 26, 2026'), False),
        (title, _FY_LEAD.replace('today raised', 'today said it had raised'), False),
        (title, _FY_LEAD.replace('today raised', 'today announced that it lowered'), False),
        (title, _FY_LEAD.replace('today raised', 'today announced that Nova raised'), False),
        (title, _FY_LEAD.replace('CDNS', 'CBOE'), False),
        (title, _FY_LEAD.replace('today ', ''), False),
    ]:
        row = item(headline, publisher='Reuters', source_facts_json=json.dumps({'source_excerpt': lead}))
        with isolated() as conn:
            queued = queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                   HE, NOW, title=HE, tickers=('CDNS',))
            assert bool(queued) == allowed, (headline, lead)
            conn.rollback()


@pytest.mark.parametrize('headline, body, allowed', [
    ('Fiscal 2026', 'FY2026', False),
    ('Fiscal Year 2026', 'FY 2026', False),
    ('Q1 FY2027', 'first quarter fiscal 2027', True),
    ('Q1 2027', 'Q2 FY2027', False),
    ('Q1 FY2027', 'Q1 FY2026', False),
    ('Q1 FY2027', 'FY2027', False),
    ('FY2027', 'fiscal year 2027', True),
])
def test_period_binding(news, headline, body, allowed):
    lead = _FY_LEAD.replace('fiscal 2026', body)
    if headline.startswith('Fiscal'):
        lead = lead.replace('today', 'on October 26, 2026')
    row = item(_FY_TITLE.replace('FY2026', headline), source_excerpt=lead)
    assert (decide(row, 'market_news').disposition in ('direct', 'digest')) == allowed


@pytest.mark.parametrize('statement, allowed', [
    ('announced today that it raised revenue guidance for FY 2026', True),
    ('announced today that it raised revenue guidance for fiscal year 2027', False),
    ('announced today that it raised revenue guidance for FY2026 two months ago', False),
    ("today said it's raised revenue guidance for FY2026 on October 26, 2026", False),
    ('announced today that it on October 26, 2026 raised fiscal 2026 revenue guidance', False),
    ('announced on October 26, 2026 that it raised FY2026 revenue guidance', False),
    ('today announced that it raised FY2026 revenue guidance for FY2027', False),
    ('today announced that it raised FY2026 revenue guidance for fiscal year 2026', True),
])
def test_announcement_cannot_redate_revision(news, statement, allowed):
    row = item(_FY_TITLE, source_excerpt='Cadence Design Systems ' + statement + '.')
    assert (decide(row, 'market_news').disposition in ('direct', 'digest')) == allowed


@pytest.mark.parametrize('canonical, variant', [
    ('FY2026', 'Full-Year 2026'),
    ('FY2026', 'full year 2026'),
    ('FY2026', 'full-year fiscal 2026'),
    ('FY2026', 'full year fiscal year 2026'),
    ('FY2026', 'full-year FY-2026'),
    ('FY2026', 'FY 2026'),
    ('FY2026', 'FY-2026'),
    ('FY2026', 'Full‑Year 2026'),
    ('Q1 FY2026', 'first-quarter fiscal 2026'),
    ('Q1 FY2026', 'Q1-FY-2026'),
    ('Q1 FY2026', 'fiscal Q1 2026'),
])
def test_horizon_variants_at_queue(news, isolated, canonical, variant):
    source = 'Cadence Design Systems (NASDAQ: CDNS) {} its {} revenue guidance to $6 billion from $5 billion.'
    fresh = 'announced today that it raised'
    for target, action, period, allowed in [
        (canonical, fresh, variant, True),
        (variant, fresh, canonical, True),
        (variant, 'on October 26, 2026 raised', variant, False),
        (variant, fresh, canonical.replace('2026', '2027'), False),
        (canonical, fresh, variant.replace('2026', '2027'), False),
    ]:
        title = _FY_TITLE.replace('FY2026', target)
        lead = source.format(action, period)
        row = item(title, publisher='Reuters', source_facts_json=json.dumps({'source_excerpt': lead}))
        with isolated() as conn:
            queued = queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                   HE, NOW, title=HE, tickers=('CDNS',))
            assert bool(queued) == allowed, (title, lead)
            conn.rollback()


@pytest.mark.parametrize('action, tail, allowed', [
    ('has today raised', '', True),
    ('has raised', ' today', True),
    ('today has raised', ', citing strong demand', True),
    ('today raised', ', citing strong demand', True),
    ('today raised', ', according to the company', True),
    ('has raised', ', citing strong demand today', False),
    ('has raised', ' on October 26, 2026, citing strong demand', False),
    ('has today raised', ' on October 26, 2026', False),
    ('had raised', ', citing strong demand today', False),
    ('has today lowered', ', citing weak demand', False),
])
def test_revision_clause(news, isolated, action, tail, allowed):
    lead = f'Cadence Design Systems (NASDAQ: CDNS) {action} its FY2026 revenue guidance to $6 billion from $5 billion{tail}.'
    row = item(_FY_TITLE, publisher='Reuters', source_facts_json=json.dumps({'source_excerpt': lead}))
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), row, 'market-news:1:v1', 'market_news',
                                  HE, NOW, title=HE, tickers=('CDNS',))) == allowed


def _range_change(prior, prior_first):
    old = f'from {prior} billion'
    new = 'to $5.8–$6.0 billion'
    return f'{old} {new}' if prior_first else f'{new} {old}'


@pytest.mark.parametrize('prior, raise_ok, lower_ok', [
    ('$5.9–$6.1', False, True),
    ('$5.7–$5.9', True, False),
    ('$5.7–$6.1', False, False),
    ('$5.9–$5.95', False, False),
    ('$5.8–$6.0', False, False),
    ('$5.8–$5.9', True, False),
    ('$5.9–$6.0', False, True),
    ('$5.9', False, False),
    ('€5.7–€5.9', False, False),
])
@pytest.mark.parametrize('prior_first', [False, True])
def test_range_direction(news, prior, raise_ok, lower_ok, prior_first):
    for verb, action, expected in [('Raises', 'raised', raise_ok), ('Lowers', 'lowered', lower_ok)]:
        title = f'Cadence Design Systems (CDNS) {verb} Full-Year Revenue Guidance to $5.8–$6.0 Billion'
        lead = f'{_ISSUER}today {action} its full-year revenue guidance {_range_change(prior, prior_first)}.'
        for event, allowed in [(lead, expected), (lead.replace('today', 'on October 26, 2026'), False)]:
            row = item(title, publisher='Reuters', source_excerpt=event)
            assert (decide(row, 'market_news').disposition in ('digest', 'direct')) == allowed, event


@pytest.mark.parametrize('prior, allowed', [('$5.9–$6.1', False), ('$5.7–$5.9', True)])
@pytest.mark.parametrize('prior_first', [False, True])
def test_range_wire_queue(feed, monkeypatch, prior, allowed, prior_first):
    title = 'Cadence Design Systems (CDNS) Raises Full-Year Revenue Guidance to $5.8–$6.0 Billion'
    lead = _WIRE_PREFIX + _ISSUER + f'today raised its full-year revenue guidance {_range_change(prior, prior_first)}.'
    _check_wire(feed, monkeypatch, True, '', lead, allowed, title)


@pytest.mark.parametrize('prior, current, allowed', [
    ('$5.7-$5.9 billion', '$5.8-$6 billion', True),
    ('$5.7 to $5.9 billion', '$5.8 to $6 billion', True),
    ('$5.9 to $6.1 billion', '$5.8 to $6 billion', False),
    ('$5.7 billion', '$5.8 to $6 billion', True),
    ('$5.7–$5.9 billion', '$6 billion', True),
    ('$5.7–$6.1 billion', '$6 billion', False),
    ('$5 billion', '$6 billion', True),
    ('$6 billion', '$5 billion', False),
])
def test_change_roles(news, prior, current, allowed):
    for change in (f'from {prior} to {current}', f'to {current} from {prior}'):
        title = 'Cadence Design Systems (CDNS) Raises Full-Year Revenue Guidance'
        lead = f'Cadence Design Systems (NASDAQ: CDNS) today raised its full-year revenue guidance {change}.'
        row = item(title, publisher='Reuters', source_excerpt=lead)
        assert (decide(row, 'market_news').disposition in ('digest', 'direct')) == allowed, change
