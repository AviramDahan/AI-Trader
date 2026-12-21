"""Presentation-only checks: synthetic notices, no model or external sends."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from news_analyst_presentation import compact_parts
from test_earnings_news_routing import dispatch

TITLE = 'UBS העלה את מחיר היעד של חברת דוגמה מ־220 ל־250 דולר'
SUMMARY = TITLE+'. החברה פועלת בשוק תחרותי. יש לה לקוחות במדינות רבות. '
INTERPRETATION = 'המהלך עשוי להשפיע על המסחר ויש לבחון את הסיכונים.'


def test_repeated_headline_removed_but_complementary_summary_not_guessed_away():
    assert compact_parts(TITLE, SUMMARY, 'SYN') == ['📊 '+TITLE, 'מניות: SYN',
        'החברה פועלת בשוק תחרותי. יש לה לקוחות במדינות רבות.']


def test_complementary_rating_and_decimal_target_survive_without_calculation():
    details = 'מחיר היעד הופחת מ־150.50 ל־125.25 דולר. ההמלצה נשארה קנייה.'
    text = '\n'.join(compact_parts('UBS עדכן את המלצתו לחברת דוגמה', details))
    assert '150.50 ל־125.25' in text and 'ההמלצה נשארה קנייה' in text
    assert '%' not in text and 'אפסייד' not in text


def test_different_targets_are_not_deduplicated_by_numeric_prefix():
    text = '\n'.join(compact_parts('מחיר היעד של UBS הוא $1500', 'מחיר היעד של UBS הוא $150.'))
    assert '$150.' in text


def test_multiple_broker_actions_remain_even_if_longer():
    text = '\n'.join(compact_parts('UBS העלה המלצה לקנייה',
        'בית ההשקעות Citi הוריד מחיר יעד ל־90 דולר. Barclays העלה מחיר יעד ל־110 דולר.'))
    assert 'Citi' in text and 'Barclays' in text and '90' in text and '110' in text


def test_no_hebrew_title_uses_existing_summary_without_new_translation_or_extraction():
    assert compact_parts(None, 'רקע כללי. UBS העלה מחיר יעד ל־120 דולר.')[0] == '📊 רקע כללי. UBS העלה מחיר יעד ל־120 דולר.'


def test_coverage_initiation_in_news_only_rendering(monkeypatch):
    from news_events.runtime import message
    from news_only_editorial import qualified_copy

    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED', 'true')
    source = 'Truist Initiates Thermo Fisher Scientific at Buy With $825 Price Target'
    broken = 'טרואיסט (Truist) מפרה את מניית Thermo Fisher Scientific לדירוג "קנייה" עם מחיר יעד של 825 דולר'
    expected = 'טרואיסט (Truist) מתחילה לסקר את מניית Thermo Fisher Scientific בדירוג "קנייה" עם מחיר יעד של 825 דולר'
    event = {'title':source, 'sources':[{'title':source}], 'published_at':'2026-12-21T13:00:00Z'}
    text = message(event, {'title_he':broken, 'summary_he':'', 'interpretation_he':''}, 'important_stock_news', ['TMO'])
    from news_analyst_routing import CONTROLS
    assert expected in CONTROLS.sub('', text)
    assert text.count('825') == 1
    assert qualified_copy(source, expected, 'detail') == (expected, 'detail')
    for action in ('Upgrades', 'May Initiate', 'Does Not Initiate', 'Maintains'):
        assert qualified_copy(source.replace('Initiates', action), broken, '') == (broken, '')
    assert qualified_copy('Broker initiates coverage of Example at Hold',
                          'הבנק מפר את מניית דוגמה בדירוג החזק', '')[0] == 'הבנק מתחיל לסקר את מניית דוגמה בדירוג החזק'


def event_and_result():
    event = {'title':'UBS raises Synthetic price target to $250 from $220',
             'published_at':'2026-11-06T14:00:00+00:00',
             'sources':[{'title':'UBS raises Synthetic price target to $250 from $220',
                         'publisher':'Licensed Publisher', 'raw_metadata':{
                             'license_url':'https://creativecommons.org/licenses/by/3.0/',
                             'license_label':'CC BY 3.0'}}]}
    result = {'title_he':TITLE, 'summary_he':SUMMARY, 'interpretation_he':INTERPRETATION}
    return event, result


def test_canonical_compact_keeps_time_license_and_attribution(monkeypatch):
    from news_events.runtime import message
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED','true')
    event, result = event_and_result()
    text = message(event,result,'important_stock_news',['SYN'])
    assert text.count('250') == 1 and '📊' in text
    assert 'משמעות אפשרית' not in text and 'שוק תחרותי' in text
    assert 'Licensed Publisher' in text and 'CC BY 3.0' in text
    assert 'https://creativecommons.org/licenses/by/3.0/' in text and 'פורסם:' in text


@pytest.mark.parametrize('topic,flag',[('important_stock_news','false'),('portfolio_watchlist','true')])
def test_flag_off_and_personal_canonical_messages_keep_existing_detail(monkeypatch,topic,flag):
    from news_events.runtime import message
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED',flag)
    event,result=event_and_result()
    text=message(event,result,topic,['SYN'])
    assert INTERPRETATION in text and 'שוק תחרותי' in text and '📊' not in text


def legacy_row():
    return dict(ticker='SYN',company='Synthetic',title='UBS raises Synthetic price target to $250 from $220',
                title_he=TITLE,summary_he=SUMMARY,interpretation_he=INTERPRETATION,
                impact='positive',materiality='high',headline_only=False,
                published_at='2026-11-06T14:00:00+00:00',publisher='Synthetic Wire',
                url='https://example.com/story',source_facts_json=json.dumps({}))


def test_legacy_stock_bulletin_is_short_and_routes_to_same_analyst_topic(monkeypatch,dispatch):
    import news_pipeline,stock_scanner
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED','true')
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_THREAD_ID','880')
    text=news_pipeline._stock_broadcast_alert_message(legacy_row())
    assert len(text)<250 and TITLE in text and text.count('250')==1
    assert 'פורסם:' in text and 'מניות: SYN' in text
    assert 'מהותיות' not in text and INTERPRETATION not in text
    assert stock_scanner.send_telegram(text,{'telegram_enabled':True},'stock_news')=='sent'
    assert dispatch.post.call_args.kwargs['data']['message_thread_id']==880


def test_non_analyst_stock_bulletin_uses_short_news_format(monkeypatch):
    from news_pipeline import _stock_broadcast_alert_message
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED','true')
    row={**legacy_row(),'title':'Synthetic opens new factory'}
    text=_stock_broadcast_alert_message(row)
    assert INTERPRETATION not in text and 'מהותיות' not in text
    assert 'חשיבות' in text and 'סימול: SYN' in text
    assert 'שוק תחרותי' in text and 'פורסם:' in text


def test_summary_deduplication_preserves_additional_lines_and_changes_to_facts():
    from news_copy import complementary_text

    title = 'הבנק דיווח על ירידה במחירי חוזים עתידיים'
    repeat = title.replace('חוזים עתידיים', 'חוזים העתידיים')
    detail = 'הירידה נרשמה בשני שווקים.'
    assert complementary_text(title, repeat + '\n' + detail) == detail
    for changed in ('הבנק לא דיווח על ירידה במחירי חוזים עתידיים',
                    'הבנק דיווח על ירידה של 2% במחירי חוזים עתידיים'):
        assert complementary_text(title, changed) == changed


@pytest.mark.parametrize('topic', ('market_news', 'important_stock_news', 'portfolio_watchlist'))
def test_canonical_topics_share_deduplication_after_translation(monkeypatch, topic):
    from news_events.runtime import message

    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED', 'false')
    event, result = event_and_result()
    event['source_excerpt'] = 'A second broker kept its recommendation unchanged.'
    title = 'החברה אישרה: מחיר היעד נשאר $250'
    repeat = 'החברה אישרה\u200f ： מחיר היעד נשאר $250.'
    caveat = 'דירוג אחר נותר ללא שינוי.'
    message_text = message(event, dict(result, title_he=title, summary_he=repeat + ' ' + caveat),
                           topic, ['SYN'])

    assert message_text.count('$250') == 1
    assert caveat in message_text


@pytest.mark.parametrize('new_detail', [
    'החברה צופה רווח של $150.50.',
    'החברה צופה הפסד של $150.05.',
    'החברה אינה צופה רווח של $150.05.',
    'החברה צופה רווח של $150.05, בכפוף לאישור.',
    'החברה צופה רווח של $150.05 בשנה הבאה.',
])
def test_display_copy_keeps_different_numbers_direction_uncertainty_and_time(new_detail):
    from news_copy import complementary_text

    title = 'החברה צופה רווח של $150.05'
    assert complementary_text(title, new_detail) == new_detail


def test_display_copy_omits_repeated_lines_and_matches_other_shown_facts():
    from news_copy import complementary_text

    title = 'הבורסה פרסמה את שעות המסחר.'
    detail = 'המסחר יסתיים בשעה 14:00.'
    explanation = 'סיום מוקדם עשוי לצמצם את חלון הנזילות.'
    assert complementary_text(title, f'{detail}\n{title}\n{detail}') == detail
    assert complementary_text(title, f'{detail} {explanation}', detail) == explanation
