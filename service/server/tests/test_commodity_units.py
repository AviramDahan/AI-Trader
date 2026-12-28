import json
from unittest.mock import Mock

import pytest

import news_quality as q
from news_commodity_units import settlement_copy, unit_feedback
from test_news_single_pass import public


BARREL = 'NYMEX WTI crude futures settle at $79.89 a barrel, down $1.04, 1.29%|FJ'


@pytest.mark.parametrize('title,expected', [
    (BARREL, ('נפט גולמי WTI', '79.89 דולר לחבית', 'ירידה של 1.04 דולר (1.29%)')),
    ('NYMEX diesel Jan. futures settle at $3.1516 a gallon|FJ', ('סולר', 'ינואר', '3.1516 דולר לגלון')),
    ('NYMEX gasoline Jan. futures settle at $2.4168 a gallon|FJ', ('בנזין', 'ינואר', '2.4168 דולר לגלון')),
    ('NYMEX Nat Gas Jan. futures settle at $2.9870/MMBTU|FJ', ('גז טבעי', 'ינואר', '2.9870 דולר ל־MMBtu')),
    ('COMEX gold Aug futures settle at $2,123.75 per ounce, up 0.22%', ('זהב', 'אוגוסט', '2,123.75 דולר לאונקיה', 'עלייה של 0.22%')),
    ('ICE Brent crude futures settle at $81.21/bbl', ('ברנט', '81.21 דולר לחבית')),
])
def test_entry_wire(public, monkeypatch, title, expected):
    row = dict(public, provider='telegram_channels', title=title,
               source_facts_json=json.dumps({'source_excerpt': title}))
    model = Mock(side_effect=AssertionError)
    monkeypatch.setattr('scanner_engine._ollama_json', model)
    draft = q.translate_public_news(row, explain=True)
    assert all(part in draft['title_he'] for part in expected)
    assert not draft['summary_he']
    model.assert_not_called()
    q._public_duplicate.assert_called_once()


@pytest.mark.parametrize('quote,correct', [
    ('$90/bbl', '90 דולר לחבית'),
    ('$2.90 a gallon', '2.90 דולר לגלון'),
    ('USD 8 per million BTU', '8 דולר ל־MMBtu'),
    ('$2,128.75 an ounce', '2,128.75 דולר לאונקיה'),
    ('$12.99/bushel', '12.99 דולר לבושל'),
    ('$4.15/lb', '4.15 דולר לליברה'),
    ('$320 per tonne', '320 דולר לטונה מטרית'),
])
def test_preserve_pair(quote, correct):
    from news_copy_evidence import copy_feedback
    price = correct.partition(' דולר')[0]
    assert not unit_feedback(quote, '', correct)
    for bad in ('', price + ' דולר', price + ' דולר למשאית', '999 דולר לחבית'):
        assert unit_feedback(quote, '', bad)
        assert copy_feedback(quote, '', bad)


def test_same_units_wrong_pair():
    title = 'Oil $82.55 a barrel, gasoline $2.9/gal'
    assert unit_feedback(title, '', '82.55 דולר לגלון, 2.9 דולר לחבית')
    assert not unit_feedback(title, '', 'בנזין 2.90 דולר לגלון, נפט 82.55 דולר לחבית')


@pytest.mark.parametrize('title,extra', [
    (BARREL, 'A second contract gained 5%'),
    (BARREL.replace(' a barrel', ''), ''),
    (BARREL.replace(' a barrel', ' per truck'), ''),
    (BARREL + ' amid supply cuts', ''),
    ('Analysts say ' + BARREL, ''),
])
def test_not_complete_wire(title, extra):
    assert settlement_copy(dict(title=title, source_excerpt=extra)) is None


def test_excerpt_quote_is_optional_but_bound_to_price():
    excerpt = 'Oil rose to $73.8 per barrel.'
    assert not unit_feedback('Oil rose', excerpt, 'מחיר הנפט עלה')
    assert unit_feedback('Oil rose', excerpt, 'מחיר הנפט עלה ל־73.8 דולר למשאית')
    assert not unit_feedback('Oil rose', excerpt, 'מחיר הנפט עלה ל־73.8 דולר לחבית')


def test_non_template_repair(public, monkeypatch):
    row = dict(public, provider='telegram_channels', title='Crude oil rises to $72.65 a barrel on tight supply')
    correct = 'מחיר הנפט הגולמי עלה ל־72.65 דולר לחבית על רקע היצע מוגבל'
    model = Mock(side_effect=[dict(title_he=correct.replace('לחבית', 'למשאית'), summary_he='', interpretation_he=''),
                              dict(title_he=correct, summary_he='', interpretation_he='')])
    monkeypatch.setattr('scanner_engine._ollama_json', model)
    draft = q.translate_public_news(row, explain=True)
    assert draft['title_he'] == correct
    assert model.call_count == 2
    assert 'לחבית' in model.call_args.args[1]['editor_feedback']
