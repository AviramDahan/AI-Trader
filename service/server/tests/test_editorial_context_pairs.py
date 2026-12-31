import json
from unittest.mock import Mock

import pytest
import scanner_engine
from news_quality import translate_public_news
from news_editorial_context import context_copy
from news_target_pairs import covered, prefer_note, target
from news_hourly_digest import _fold_story, _story
from test_news_single_pass import public

RECAP = 'COIN Stock Heads For Fourth Straight Monthly Decline As BTIG Cuts Coinbase Price Target — What Investors Need To Know'
NOTE = 'BTIG Adjusts Price Target on Coinbase Global to $170 From $240'
VIEW = 'ServiceNow Fell 39%, But The Business Changed Far Less'
PROFILE = "Ocean Spray Is a $2B-a-Year Business Owned by 700 Farming Families. They Narrowly Rejected PepsiCo's Offer"
RANK = "Biogen (BIIB) Upgraded to Buy: Here's Why"


def source(title, **kw):
    return dict(dict(title=title, scope='universe', fetched_at='2026-12-29T14:49:28Z',
                     published_at='2026-12-29T11:23:00Z', verified_tickers_json='["COIN"]',
                     url='', source_facts_json='{}'), **kw)


@pytest.mark.parametrize('title,by,body,ticker,words', [
    (RANK, 'Zacks', '', 'BIIB', ['Biogen', 'Buy', 'זהות הגוף']),
    (RANK.replace('Biogen (BIIB)', 'Ecolab (ECL)'), 'Zacks', '', 'ECL', ['Ecolab', 'זהות הגוף']),
    ('Summit (SUM) Downgraded to Sell', 'Credit Daily', '', 'SUM', ['Summit', 'ירד', 'Sell']),
    ('Summit (SUM) Upgraded to Buy on the Equity Rank', 'Daily', '', 'SUM', ['Equity Rank']),
    (VIEW, 'Trefis', '', 'NOW', ['39%', 'תקופת השינוי לא צוינה', 'להערכת']),
    ('Pine Stock Rose 12% Over 3 Months, Yet Its Fundamentals Changed Less', 'Opinion', '', 'PI',
     ['12%', '3 חודשים', 'עלתה']),
    (VIEW, 'Research', 'ServiceNow shares fell 39% over the last 3 months.', 'NOW', ['3 חודשים']),
    (PROFILE, 'Benzinga', '', 'PEP', ['2 מיליארד', 'מחזור', '700', 'דחו ברוב דחוק', 'במועד שלא צוין']),
    ("Cedar Is a $55 Million-a-Year Business Owned by 40 Employees. They Rejected Acme’s Bid in 2019",
     'Market Daily', '', 'ACME', ['55 מיליון', '40 עובדים', '2019']),
])
def test_translation(public, monkeypatch, title, by, body, ticker, words):
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError))
    row = dict(public, title=title, original_publisher=by, scope='universe', provider='yahoo_priority',
               verified_tickers_json=json.dumps([ticker]), source_facts_json=json.dumps({'source_excerpt': body}))
    text = translate_public_news(row, explain=True)['title_he']
    assert by in text and all(w in text for w in words), text
    assert not any(w in text for w in ['היום', 'בשווי', 'אנליסט', '2004'])


@pytest.mark.parametrize('title,body', [
    (RANK, 'Central Bank initiated coverage.'), (RANK+' by Morgan Stanley', ''),
    (VIEW, 'Apple stock fell 39% over 12 months'), (VIEW, 'ServiceNow shares rose 39% in 3 months'),
    (VIEW.replace('ServiceNow', 'Acme Revenue'), ''), (VIEW.replace('Fell', 'May Fall'), ''),
    (PROFILE.replace('Rejected', 'Accepted'), ''), (PROFILE.replace('a-Year', 'a-Month'), ''),
    (PROFILE, 'The company just received another proposal.'),
    ('Acme rejected a new offer today', ''), ('Bright reports Q3 revenue of $2B', ''),
])
def test_leave_distinct_claims_intact(title, body):
    assert not context_copy(dict(title=title, source_excerpt=body, publisher='Daily'))


def test_same_intake_both_orders_and_restart():
    a,b = source(RECAP), source(NOTE)
    for items in ([a,b],[b,a]):
        assert prefer_note(items) == [b,a]
    shown = dict(title='עדכון מחיר יעד', tickers=['COIN'])
    assert _fold_story(_story(a), shown, [(_story(b), shown)], '') == (shown,'')
    assert _fold_story(_story(b), shown, [(_story(a), shown)], '')[1]


@pytest.mark.parametrize('change', [
    dict(title=NOTE.replace('BTIG', 'UBS')), dict(title=NOTE.replace('170', '310')),
    dict(title=NOTE.replace('Coinbase', 'Other')), dict(title=NOTE+', Keeps Buy Rating'),
    dict(fetched_at='2026-12-29T15:00:00Z'), dict(published_at='2026-12-28T11:23:00Z'),
    dict(source_facts_json=json.dumps({'source_excerpt':'Earnings beat expectations.'})),
])
def test_preserve_other_changes(change):
    b = source(NOTE)
    b.update(change)
    assert not covered(target(source(RECAP)), target(b), ['COIN'])


def test_no_wildcard_joins():
    assert not covered(target(source(RECAP)),target(source(NOTE)), ['ABC'])
    assert not target(source('COIN Wins Approval As BTIG Cuts Coinbase Price Target'))
    assert not covered(target(source(NOTE)),target(source(NOTE.replace('170','160'))), ['COIN'])
    a = source('ACM Shares Rise After North Capital Raises Acme Price Target')
    b = source('North Capital Raises Acme Price Target to $17 From $12')
    assert covered(target(a), target(b), ['ACM'])
