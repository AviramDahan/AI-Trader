"""Reconstructed source examples only. No assertion that these were the ingested headlines."""
import json
from unittest.mock import Mock

import pytest
import scanner_engine
from news_claim_context import claim_copy, context_missing
from news_hourly_digest import _route
from news_quality import translate_public_news
from test_news_single_pass import public

POLICY = 'China state planner allocates 40 billion yuan from special treasury bonds for 2027 trade-in subsidies'
STAKE = 'Invesco increased its stake in Cedar by 83% in Q3, as of September 30'
MOD = 'Lockheed Martin receives a $69.8M contract modification'
CONSENSUS = 'Tesla publishes company-compiled analyst consensus estimates 15% YoY growth in Q4 2026 deliveries'


@pytest.mark.parametrize('title,body,terms', [
    (POLICY, '', ['הקצאת', '40 מיליארד יואן', '2027', 'טרייד']),
    (STAKE, 'The report was filed on November 16.', ['83%', 'Q3', 'September 30', 'November 16']),
    (MOD, '', ['69.8 מיליון דולר', 'חוזה קיים']),
    (CONSENSUS, '', ['אנליסטים', 'שריכזה החברה', '15%', 'אשתקד', 'Q4 2026']),
    ('Summit reduces holdings in Alpine by 11% during the second quarter', '', ['צמצמה', 'second quarter']),
    ('Oak receives a $23 million extension to an existing contract', '', ['הארכת', '23 מיליון']),
    ('Nordic analyst consensus sees 8% year-over-year decline in revenue', '', ['ירידה', 'הכנסות']),
    ('Japan finance ministry issues 12 billion yen in sovereign bonds for infrastructure spending',
     '', ['הנפקת', '12 מיליארד ין']),
])
def test_public(public, monkeypatch, title, body, terms):
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError))
    row = dict(public, title=title, original_publisher='Wire', scope='universe', provider='yahoo_priority',
               source_facts_json=json.dumps({'source_excerpt': body}))
    result = translate_public_news(row, explain=True)
    assert all(t in result.get('title_he', '') for t in terms), result
    assert not any(t in result['title_he'] for t in ['היום','חוזה חדש','תחזית החברה'])


@pytest.mark.parametrize('title', [POLICY, POLICY.upper(), POLICY.replace('China state planner','India government'),
                                  POLICY.replace('allocates','earmarks').replace('2027 ', '')])
def test_macro(public, monkeypatch, title):
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID','212')
    assert _route(dict(public, title=title), 'market_news', 'ignored') == 'macro_news'
    assert 'הנפקת' not in claim_copy(title, '')


@pytest.mark.parametrize('title', [
    'China Motors allocates 40 billion yuan for vehicle trade-ins',
    'Cedar Bank buys government bonds for its portfolio',
    'Analysts expect China to issue special bonds',
    'Canada government may allocate 40 billion dollars from treasury bonds for fiscal stimulus',
    'Alpine secures a $5 million new contract',
    'Acme wins up to $25 million in contract modifications',
    'Nordic estimates 9% growth in Q2 revenue',
    'Analysts raise target on Tesla shares',
    'Cedar raises stake in Oak to 83% in Q3', 'Holder reports a new position today',
])
def test_adjacent(public, monkeypatch, title):
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID','212')
    assert not claim_copy(title, '')
    assert _route(dict(public, title=title), 'market_news', 'ignored') != 'macro_news'


@pytest.mark.parametrize('title', [MOD, STAKE, POLICY, CONSENSUS])
def test_preserve_extra_facts(title):
    assert not claim_copy(title, 'The firm also provided new information.')


def test_misstatement():
    assert context_missing(MOD, '', 'חוזה חדש בסך 69.8 מיליון דולר')
    assert context_missing(CONSENSUS, '', 'תחזית החברה מצביעה על עלייה של 15%')


def test_same_award_body():
    source = 'Oak wins a $12M contract'
    assert 'שינוי בחוזה קיים' in claim_copy(source, 'This award is a modification of an existing contract.')
    assert not claim_copy(source, 'Another award is a modification of an existing contract.')
    assert context_missing(STAKE, '', 'החברה הגדילה את החזקתה ב־83% היום')
    assert not context_missing(STAKE, '', 'החברה הגדילה את החזקתה ב־83% ברבעון השלישי')


@pytest.mark.parametrize('title', [
    "China's state planner allocates 40 billion yuan in ultra-long special treasury bond funds for 2027 consumer goods trade-ins",
    POLICY + ', ministry says', POLICY + ' as demand slows',
    'Canada government earmarks 2 billion dollars in government bond proceeds for infrastructure spending',
])
def test_routing_with_context(public, monkeypatch, title):
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID','212')
    assert _route(dict(public, title=title), 'market_news', '') == 'macro_news'
    assert context_missing(title, '', 'הנפקת אג״ח חדשות בלבד')


@pytest.mark.parametrize('title,body,bad,good', [
    ('Oak wins a $12M contract', 'This award is a modification of an existing contract. It takes effect immediately.',
     'חברת Oak זכתה בחוזה חדש בסך 12 מיליון דולר', 'שינוי בחוזה קיים של Oak בסך 12 מיליון דולר'),
    ('Oak analyst consensus sees 15% YoY growth in Q4 deliveries', 'The company compiled the estimates.',
     'חברת Oak צופה עלייה של 15% במסירות ברבעון הרביעי לפי האנליסטים',
     'לפי הערכות האנליסטים שריכזה Oak צפויה עלייה של 15% במסירות ברבעון הרביעי לעומת אשתקד'),
])
def test_model_with_additional_evidence(public, monkeypatch, title, body, bad, good):
    assert not context_missing(title, body, good)
    row = dict(public, title=title, original_publisher='Wire', scope='universe', provider='yahoo_priority',
               source_facts_json=json.dumps({'source_excerpt': body}))
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(return_value=dict(title_he=bad, summary_he='')))
    with pytest.raises(ValueError, match='news_public_translation_incomplete'):
        translate_public_news(row, explain=True)
