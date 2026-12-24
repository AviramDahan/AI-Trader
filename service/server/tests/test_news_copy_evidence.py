"""Dec 17–23 QA. Reconstructed fixtures. Times are synthetic, not delivery evidence. No remote calls."""
from datetime import datetime
from unittest.mock import Mock, patch

import pytest

import news_quality as quality
from news_pipeline import _queue_general_bulletin
from news_public_facts import message_reason, UNGROUNDED
from test_news_single_pass import public


@pytest.mark.parametrize('source,bad,good', [
    ('US holiday retail sales rise 5.7%, says Mastercard SpendingPulse',
     'מכירות קמעונאות בחג בישראל עלו ב-5.7%, כך על פי Mastercard SpendingPulse', 'מכירות החגים בארה״ב עלו ב־5.7%'),
    ('Brent crude rises to $72 per barrel', 'נפט גריד עלה ל־72 דולר לגלובל', 'נפט ברנט עלה ל־72 דולר לחבית'),
    ('EIA natural gas inventories fell 50 Bcf', 'מלאי הגז ירד ב־50 מיליון רגל מעוקבת',
     'מלאי הגז ירד ב־50 מיליארד רגל מעוקבת'),
    ('Swiss exports rise to CHF 2.4 billion', 'היצוא השווייצרי עלה ל־2.4 מיליון פרנק',
     'היצוא השווייצרי עלה ל־2.4 מיליארד פרנק'),
    ('Energy shares gain in after-hours trading', 'המניות עלו במסחר שלא היה שעות',
     'המניות עלו במסחר שלאחר שעות הפעילות'),
    ('Shares offer a 5.9% dividend yield', 'החברה משלמת לפנסיונרים 5.9%', 'תשואת הדיבידנד של המניה היא 5.9%'),
    ('Court confirms maximum possible fine of 10%', 'בית המשפט הטיל קנס של 10%', 'אושרה תקרת קנס של 10%'),
    ('FDA approves a companion diagnostic for cancer therapy', 'התרופה קיבלה אישור FDA', 'הבדיקה הנלווית קיבלה אישור FDA'),
    ('Company agrees to $964 million penalty, $764 million net after credit',
     'הקנס הכולל הוא 764 מיליון דולר', 'קנס כולל של 964 מיליון דולר, נטו 764 מיליון דולר אחרי זיכוי'),
    ('Analyst recommends buying technology shares', 'אני ממליץ לקנות מניות טכנולוגיה', 'אנליסט ממליץ לקנות מניות טכנולוגיה'),
    ('Central bank holds policy rate at 2.50%, bank rate at 2.75%',
     'ריבית המדיניות נותרה על 2.75%', 'ריבית המדיניות נותרה על 2.5%'),
    ('Central bank holds rates unchanged', 'הבנק המרכזי הותיר את הריבית ללא שינוי, אך', 'הבנק המרכזי הותיר את הריבית ללא שינוי'),
])
def test_wire(public, source, bad, good):
    row = dict(public, title=source, published_at='2026-12-23T11:42:00Z')
    assert message_reason(row, bad) == UNGROUNDED
    assert message_reason(row, good) is None


@pytest.mark.parametrize('country', ['Canada', 'France', 'Germany', 'South Africa'])
def test_global_ppi(public, country):
    row = dict(public, provider='telegram_channels', title=f'{country} PPI YoY rises 1.7%')
    assert message_reason(row, 'מדד המחירים לצרכן עלה ב־1.7%') == UNGROUNDED
    assert message_reason(row, 'מדד המחירים ליצרן עלה ב־1.7%') is None
    assert message_reason(dict(row, title='CPI and PPI rose'), 'מדד המחירים לצרכן עלה לצד מדד המחירים ליצרן') is None


def test_repair_source_identity(public, monkeypatch):
    row = dict(public, title='AbbVie (ABBV) Raises Its Dividend 5.2% as Humira Sales Fall 31%', scope='universe', published_at='2026-12-23T11:00:00Z')
    good = 'AbbVie מעלה את הדיבידנד ב־5.2% עם ירידה של 31% במכירות Humira'
    def draft(text):
        return dict(title_he=text, summary_he='', interpretation_he='')
    model = Mock(side_effect=[draft(good.replace('AbbVie', 'אביה')), draft(good)])
    monkeypatch.setattr('scanner_engine._ollama_json', model)
    assert quality.translate_public_news(row, explain=True)['title_he'] == good
    assert model.call_count == 2


def test_direct_long_copy(public, monkeypatch):
    monkeypatch.setenv('STOCK_SCANNER_GENERAL_NEWS_ENABLED', 'true')
    row = dict(public, provider='telegram_channels', source_kind='telegram_post', title='Central bank economic projections')
    cur = Mock(rowcount=1)
    cur.fetchone.return_value = None
    title = ('הבנק צופה צמיחה מתונה. ' * 15) + 'התחזית מותנית בנתוני התעסוקה הקרובים.'
    detail = ('המשק התרחב בשנה החולפת. ' * 22) + 'התחזית תלויה גם ביבוא.'
    stamp = '2026-12-23T18:35:00+00:00'
    row.update(published_at=stamp)
    with patch('news_hourly_digest.queue_or_send', return_value=True) as queue:
        assert _queue_general_bulletin(cur, row, dict(title_he=title, summary_he=detail),
                                       datetime.fromisoformat(stamp), stamp, translation_only=True)
    rendered = queue.call_args.args[4]
    assert title in rendered and detail in rendered


def test_settlement_preserves_numbers_and_units_without_an_extra_call(public, monkeypatch):
    row = dict(public, title='Brent crude futures settle at $90.65/bbl, down $3.25, 3.46%|FJ',
               published_at='2026-12-23T19:00:00Z', provider='telegram_channels')
    bad = 'חוזים עתידיים לנפט גריד (Brent) נסגרו על 90.65 דולר לגלובל, ירידה של 3.25 דולר, 3.46%|FJ'
    model = Mock(return_value=dict(title_he=bad, summary_he=''))
    monkeypatch.setattr('scanner_engine._ollama_json', model)
    translation = quality.translate_public_news(row, explain=True)
    assert translation['title_he'] == bad.replace('גריד', 'ברנט').replace('לגלובל', 'לחבית')
    assert model.call_count == 1


@pytest.mark.parametrize('title,copy', [
    ('US and Israel discuss trade', 'ישראל וארה״ב דנו בסחר'),
    ('Output rose 2 million, sales rose 2 billion', 'התפוקה עלתה ב־2 מיליון והמכירות ב־2 מיליארד'),
    ('Court sets maximum fine of 10%', 'בית המשפט הטיל קנס של עד 10%'),
    ('Policy rate at 2.50% in October, policy rate at 2.75% in December', 'ריבית המדיניות עלתה ל־2.75% בדצמבר'),
    ('US natural gas inventories rose 8 Bcf', 'מלאי הגז עלה ב־8 Bcf'),
])
def test_do_not_rewrite_ambiguous_facts(public, title, copy):
    assert message_reason(dict(public, title=title), copy) is None
