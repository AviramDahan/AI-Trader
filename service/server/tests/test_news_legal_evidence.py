"""Settlement-fund lifecycle and amount grounding, with no external calls."""
from unittest.mock import Mock

import pytest

from news_copy_evidence import copy_feedback
from news_public_facts import message_reason, UNGROUNDED
from test_news_single_pass import public


def test_headline_only_closure_translation_and_retained_copy(public, monkeypatch):
    import news_quality as quality

    row = dict(public, title='U.S. judge closes $40 million fund from Musk, Tesla SEC settlement',
               provider='yahoo_priority')
    bad = 'שופט אמריקאי סוגר קרן של 40 מיליון דולר מוסכם על ידי Musk ו-Tesla עם ה-SEC'
    good = 'שופט אמריקאי סוגר קרן בסך 40 מיליון דולר שהוקמה במסגרת הסדר של Musk ו-Tesla עם ה-SEC'
    model = Mock(side_effect=[dict(title_he=t, summary_he='', interpretation_he='') for t in (bad, good)])
    monkeypatch.setattr('scanner_engine._ollama_json', model)
    assert quality.translate_public_news(row, explain=True)['title_he'] == good
    assert model.call_count == 2
    assert message_reason(row, bad) == UNGROUNDED
    assert message_reason(row, good) is None


@pytest.mark.parametrize('title,good,bad', [
    ('Court closes $12.5M settlement fund',
     'בית המשפט סגר את קרן הפשרה בסך 12.5 מיליון דולר',
     'בית המשפט אישר הסדר פשרה בסך 12.5 מיליון דולר'),
    ('Regulator winds up the $3 million compensation fund under a 2017 settlement',
     'הרשות סגרה קרן פיצויים של 3 מיליון דולר במסגרת הסדר משנת 2017',
     'הרשות הקימה קרן פיצויים של 3 מיליון דולר במסגרת הסדר משנת 2017'),
    ('Tribunal orders closure of the settlement fund',
     'בית הדין הורה על סגירת קרן ההסדר',
     'בית הדין הורה על הקמת קרן ההסדר'),
    ('Agency closed the $600,000 restitution fund from a civil settlement',
     'קרן ההשבה בסך 600 אלף דולר במסגרת הסדר אזרחי נסגרה',
     'הרשות הטילה קנס חדש של 600 אלף דולר במסגרת הסדר אזרחי'),
    ('Judge shuts down $8 million settlement fund, returns $300,000 balance',
     'השופט סגר את קרן הפשרה בסך 8 מיליון דולר והחזיר יתרה של 300 אלף דולר',
     'השופט סגר את קרן הפשרה בסך 300 אלף דולר והחזיר יתרה של 8 מיליון דולר'),
    ('Judge closes $14 million settlement fund after $15 million distribution',
     'השופט סגר קרן הסדר בסך 14 מיליון דולר לאחר חלוקה של 15 מיליון דולר',
     'השופט סגר קרן הסדר בסך 15 מיליון דולר לאחר חלוקה של 14 מיליון דולר'),
])
def test_lifecycle_and_fund_value(title, good, bad):
    assert copy_feedback(title, '', good) is None
    assert copy_feedback(title, '', bad)


@pytest.mark.parametrize('title', [
    'Court approves a $9 million settlement establishing a compensation fund',
    'City agrees to $14 million settlement',
    'Agency distributes remaining balance from a 2015 settlement fund',
    'Court closes case against pension fund after settlement',
    'Growth fund closes $50 million investment round',
    'Judge declines to close the settlement fund',
    'Judge rejects closure of the settlement fund',
    'Regulator has not closed the settlement fund',
])
def test_other_actions_do_not_require_closure(title):
    from news_legal_evidence import legal_feedback
    assert legal_feedback(title, 'הודעה על הסדר') is None


@pytest.mark.parametrize("text", [
    "בית המשפט לא סגר את קרן הפשרה בסך 40 מיליון דולר",
    "קרן הפשרה בסך 40 מיליון דולר טרם נסגרה",
    "בית המשפט סגר את קרן הפשרה בסך 40 מיליון דולר והטיל קנס חדש של 40 מיליון דולר",
    "בית המשפט סגר את קרן הפשרה בסך 40 מיליון דולר ואישר הסדר חדש",
])
def test_closure_not_negated_or_conflated(public, text):
    row = dict(public, title="Court closes $40 million settlement fund")
    assert copy_feedback(row["title"], "", text)
    assert message_reason(row, text) == UNGROUNDED


def test_passive_decimal_and_distribution_context(public):
    title = "Court closes $12.5M settlement fund"
    assert message_reason(dict(public, title=title), "קרן הפשרה בסך 12.5 מיליון דולר נסגרה") is None
    assert copy_feedback(title, "Court imposes a new fine", "בית המשפט סגר את קרן הפשרה בסך 12.5 מיליון דולר והטיל קנס חדש") is None
    title = "Judge closes $14 million settlement fund after $15 million distribution"
    assert copy_feedback(title, "", "השופט סגר קרן הסדר לאחר חלוקה של 14 מיליון דולר")
