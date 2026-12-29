"""Synthetic USD contract terms, no publication or provider access."""
from unittest.mock import Mock

import pytest

from news_contract_evidence import contract_feedback
from test_news_single_pass import public


@pytest.mark.parametrize('title,excerpt,good,bad', [
    ('Atlas wins $100 million logistics contract', '',
     'אטלס זכתה בחוזה בשווי 100 מיליון דולר', 'אטלס זכתה בחוזה של עד 100 מיליון דולר'),
    ('Atlas wins a $100 million contract', 'The contract has a maximum value of $100M.',
     'אטלס זכתה בחוזה של עד 100 מיליון דולר', 'אטלס זכתה בחוזה בשווי 100 מיליון דולר'),
    ('Luna wins a $45M contract', 'This amount represents a ceiling, not guaranteed revenue.',
     'לונה זכתה בחוזה של עד 45 מיליון דולר', 'לונה זכתה בחוזה בשווי 45 מיליון דולר'),
    ('Cove wins a $70M contract, with options bringing the total to $120M', '',
     'החברה זכתה בחוזה של 70 מיליון דולר, כולל אופציות השווי יגיע ל־120 מיליון דולר',
     'החברה זכתה בחוזה של 70 מיליון דולר, השווי הכולל הוא 120 מיליון דולר'),
    ('Lake signs a contract worth up to US$1.2 billion', '',
     'לייק חתמה על חוזה בתקרה של 1.2 מיליארד דולר', 'לייק חתמה על חוזה בשווי 1.2 מיליארד דולר'),
    ('Linden receives contract with a ceiling of $600,000', '',
     'לינדן זכתה בחוזה של עד 600 אלף דולר', 'לינדן זכתה בחוזה של עד 600 מיליון דולר'),
    ('Field wins a $40M contract', 'The potential value is $40 million including options.',
     'פילד זכתה בחוזה בשווי 40 מיליון דולר כולל אופציות', 'פילד זכתה בחוזה בשווי 40 מיליון דולר'),
    ('Atlas signs $50M contract', 'Only $3 million will be obligated at award.',
     'אטלס חתמה על חוזה בשווי 50 מיליון דולר, הוקצו 3 מיליון דולר',
     'אטלס חתמה על חוזה בשווי 3 מיליון דולר, הוקצו 50 מיליון דולר'),
    ('North wins contract worth up to $90M, with $2M obligated', '',
     'נורת זכתה בחוזה של עד 90 מיליון דולר, הוקצו 2 מיליון דולר',
     'נורת זכתה בחוזה של עד 2 מיליון דולר, הוקצו 90 מיליון דולר'),
    ('Metro awarded contract with $10 million committed, ceiling of $100 million', '',
     'הוקצו 10 מיליון דולר, תקרת החוזה 100 מיליון דולר',
     'הוקצו 100 מיליון דולר, תקרת החוזה 10 מיליון דולר'),
    ('Indigo wins contract worth USD 4 million', 'Annual revenue is $8 million.',
     'אינדיגו זכתה בחוזה של 4 מיליון דולר', 'אינדיגו זכתה בחוזה של 8 מיליון דולר'),
])
def test_amount_roles(title, excerpt, good, bad):
    assert contract_feedback(title, excerpt, good) is None
    assert contract_feedback(title, excerpt, bad)


@pytest.mark.parametrize('text', [
    'החברה זכתה בחוזה חדש',
    'החברה זכתה בחוזה עם תשלום מובטח של 6 מיליון דולר',
    'החברה זכתה בחוזה של 6 מיליון דולר. הסכום מובטח',
    'החברה תקבל 6 מיליון דולר במזומן',
    'הוקצו 6 מיליון דולר לחוזה',
    'החברה זכתה בחוזה בסך 6 מיליון דולר, כולל אופציות',
])
def test_unqualified_award(text):
    assert contract_feedback('Summit wins $6M contract', '', text)


@pytest.mark.parametrize('title', [
    'Soybean futures contracts settle at $12',
    'Atlas wins $20 million in contract dispute',
    'Consumer spending contracts as wages fall',
    'Cedar signs a supply contract with Meadow',
    'Metro wins a C$45 million contract',
])
def test_unrelated(title):
    assert contract_feedback(title, '', 'עדכון שוק חדש') is None


def test_mock_translation_and_retained_copy(public, monkeypatch):
    import news_quality as quality
    from news_public_facts import message_reason, UNGROUNDED
    row = dict(public, title='Delta Industries wins a contract worth up to $32 million')
    bad = 'דלתא זכתה בחוזה בשווי 32 מיליון דולר'
    good = 'דלתא זכתה בחוזה בשווי של עד 32 מיליון דולר'
    model = Mock(side_effect=[dict(title_he=t, summary_he='', interpretation_he='') for t in (bad, good)])
    monkeypatch.setattr('scanner_engine._ollama_json', model)
    assert quality.translate_public_news(row, explain=True)['title_he'] == good
    assert model.call_count == 2
    assert message_reason(row, bad) == UNGROUNDED
    assert message_reason(row, good) is None


@pytest.mark.parametrize('term', ['represents a ceiling', 'is the maximum', 'represents the maximum value'])
def test_limit_after_amount(term):
    title = 'Atlas wins $100 million contract'
    body = f'The $100 million {term}, not a guaranteed payment.'
    assert contract_feedback(title, body, 'אטלס זכתה בחוזה בשווי 100 מיליון דולר')
    assert not contract_feedback(title, body, 'אטלס זכתה בחוזה בסך של עד 100 מיליון דולר')
