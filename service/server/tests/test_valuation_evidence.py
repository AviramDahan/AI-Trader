import json
from unittest.mock import Mock

import pytest
import news_quality as q
import scanner_engine
from news_valuation_evidence import valuation_copy
from test_news_single_pass import public


TITLE = 'MercadoLibre (MELI) Stock Still Looks Below Fair Value As Shares Fell 24%'
ALT = 'Bright River Shares Appear Overvalued After Shares Gained 8.5%'


@pytest.mark.parametrize('title,body,expected', [
    (TITLE, '', ['מניית MercadoLibre', 'מתחת לשווי ההוגן', 'ירדה ב־24%', 'התקופה לא צוינה']),
    (TITLE, 'MercadoLibre shares fell 24% over the past 12 months.',
     ['ירדה ב־24%', '12 חודשים']),
    (ALT + ' in the last 3 weeks', '', ['מניית Bright River', 'מעל לשווי ההוגן', 'עלתה ב־8.5%', '3 שבועות']),
    (ALT, 'Bright River stock gained 8.5% during the past year', ['במשך שנה']),
])
def test_public_period(public, monkeypatch, title, body, expected):
    row = dict(public, provider='yahoo_priority', title=title, scope='universe',
               verified_tickers_json='["MELI"]' if title == TITLE else '["BRIV"]',
               original_publisher='Simply Wall St.', source_facts_json=json.dumps({'source_excerpt': body}))
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError))
    monkeypatch.setenv('AI_INFERENCE_MODE', 'ollama_first')
    result = q.translate_public_news(row, explain=True)
    text = result['title_he']
    assert 'לפי הערכת Simply Wall St' in text
    assert all(word in text for word in expected)
    assert 'DCF' not in text and not result['summary_he']
    assert q._public_duplicate.call_count == 1


@pytest.mark.parametrize('title,body', [
    (TITLE, 'OtherCo shares fell 24% over the past year'),
    (TITLE, 'MercadoLibre shares fell 24.1% over the past year'),
    (TITLE, 'MercadoLibre shares rose 24% over the past year'),
    (TITLE + ' over the last 6 months', 'MercadoLibre shares fell 24% over the past year'),
    (TITLE + ' after releasing earnings', ''), (TITLE.replace('Looks', 'Does Not Look'), ''),
    ('Why ' + ALT, ''), (TITLE + '?', ''),
])
def test_no_unverified_compaction(title, body):
    assert not valuation_copy(dict(title=title, source_excerpt=body))


def test_attribution_and_time_for_model_and_retained_text():
    from news_valuation_evidence import valuation_feedback
    text = 'המניה נסחרת מתחת לשווי ההוגן לאחר ירידה של 24%'
    assert valuation_feedback(TITLE, 'Additional source details', text)
    assert valuation_feedback(TITLE, '', 'לפי הכותבים, ' + text + ' אתמול')
    assert not valuation_feedback(TITLE, '', 'לפי הכותבים, ' + text)


@pytest.mark.parametrize('tail,body,period', [
    (' in days', '', 'ימים'),
    (' over the past months', '', 'חודשים'),
    ('', 'Bright River shares gained 8.5% in weeks', 'שבועות'),
    ('', 'Bright River shares gained 8.5% over the past years', 'שנים'),
])
def test_unspecified_plural_does_not_become_one(public, monkeypatch, tail, body, period):
    row = dict(public, title=ALT + tail, provider='yahoo_priority', scope='universe',
               source_facts_json=json.dumps({'source_excerpt': body}))
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError))
    assert q.translate_public_news(row, explain=True)['title_he'].endswith('במשך ' + period)
