"""Regression coverage for attributed facts and licensed-source relevance."""
from unittest.mock import Mock

import pytest

from news_publication_gate import decide


@pytest.mark.parametrize('title,reason', [
    ('S&P upgrades Cedar Motors to ’BB’ on stronger operating performance and lower leverage',
     'issuer_credit_rating_change'),
    ("Fitch Ratings downgrades Northstar Power to 'BBB-' from 'BBB' on higher leverage",
     'issuer_credit_rating_change'),
    ('Cedar Lifesciences Sees Up to 10.5% Sales Growth in 2027 as Valve Portfolio Expands',
     'quantified_issuer_forecast'),
    ('Orchid Systems projects 2027 revenue of $750 million', 'quantified_issuer_forecast'),
])
def test_confirmed_material_change_enters_market_digest(title, reason):
    result = decide({'title':title,'provider':'yahoo_priority'}, 'stock_news')
    assert (result.disposition, result.topic, result.reason) == ('digest', 'stock_news', reason)


@pytest.mark.parametrize('title', [
    'S&P could upgrade Cedar Motors to BB if margins improve',
    'Will Fitch upgrade Northstar Power to BBB?',
    'Analysts expect Cedar 2027 sales growth of 10.5%',
    'Orchid Systems reports Q3 revenue of $750 million',
    'Cedar expects 10.5% sales growth in 2027, as previously projected',
])
def test_preview_recap_or_actual_results_are_not_new_guidance(title):
    from news_event_evidence import quantified_issuer_forecast, rated_issuer_change

    assert quantified_issuer_forecast(title) is None
    assert rated_issuer_change(title) is None


def test_guidance_cannot_be_rendered_as_actual():
    from news_public_facts import UNGROUNDED, message_reason

    row = {'title':'Cedar Lifesciences Sees Up to 10.5% Sales Growth in 2027'}
    assert message_reason(row, 'החברה צופה צמיחה של עד 10.5% ב־2027') is None
    assert message_reason(row, 'החברה דיווחה על צמיחה של 10.5% ב־2027') == UNGROUNDED


@pytest.mark.parametrize('title,disposition', [
    ('What a football tournament asks the state media to prove','hold'),
    ('Democracy must take root after the local election','hold'),
    ('China approves new 22% import tariffs on US goods','direct'),
])
def test_licensed_news_requires_market_fact_at_queue_and_dispatch(monkeypatch,title,disposition):
    from news_public_facts import outbox_reason

    monkeypatch.setenv('TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED','true')
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED','true')
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE','news_only')
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED','true')
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED','false')
    monkeypatch.setattr('news_events.control.state',lambda _: {'mode':'phase1'})
    row = {'title':title,'provider':'global_voices','source_facts_json':'{}'}
    assert decide(row,'market_news').disposition == disposition
    cursor = Mock()
    cursor.execute.return_value.fetchone.return_value = row
    assert outbox_reason(cursor,'market-news:42:v1','כתבה מ־Global Voices','עדכון') is None
    result = outbox_reason(cursor,'market-news:42:v1','market_news','עדכון')
    assert result == ('licensed_no_market_fact' if disposition=='hold' else None)
