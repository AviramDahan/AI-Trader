"""Synthetic Macro translations; no live feeds, model, database or delivery."""
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import news_quality as quality
from news_pipeline import _queue_general_bulletin
from news_public_facts import UNGROUNDED, message_reason
from telegram_presentation import LRI, PDI, telegram_text


def market(title, excerpt=''):
    return dict(id=17, scope='market', provider='telegram_channels', source_kind='telegram_post',
                published_at='2026-12-01T12:00:00+00:00',
                title=title, headline_only=not excerpt, source_facts_json=json.dumps({'source_excerpt': excerpt}))


def draft(title, summary=''):
    return dict(title_he=title, summary_he=summary)


SALES = market('US retail sales held steady in November, but core spending beat expectations')
OUTPUT = market('US industrial production rose 0.5%', 'Capacity utilization: 76.7%')
SALES_HE = 'המכירות הקמעונאיות בארה״ב נותרו ללא שינוי בנובמבר, אך הוצאות הליבה עלו על הציפיות'
OUTPUT_HE = 'התפוקה התעשייתית בארה״ב עלתה ב־0.5%'
CAPACITY = 'ניצולת כושר הייצור: 76.7%'


@patch.dict(os.environ, AI_TRADER_CLOUD='false', AI_TRADER_OPERATION_MODE='news_only',
            STOCK_SCANNER_GENERAL_NEWS_ENABLED='true',
            STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED='true',
            STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED='false',
            TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED='true',
            TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED='false')
@patch('news_quality.recent_events', return_value=[])
@patch('scanner_engine._ollama_json')
class TestMacroTranslation(TestCase):
    def test_repair_full_month_clause_or_capacity_label_from_source(self, model, peers):
        for row, bad, good, hint in (
            (SALES, draft(SALES_HE.replace('נותרו ללא שינוי בנובמבר', 'נתמו בנovember')),
             draft(SALES_HE), 'month'),
            (OUTPUT, draft(OUTPUT_HE, 'ניצולת产能: 76.7%'), draft(OUTPUT_HE, CAPACITY), 'capacity'),
        ):
            with self.subTest(source=row['title']):
                model.reset_mock()
                model.side_effect = [bad, good]
                result = quality.analyze_one(row)
                self.assertEqual(model.call_count, 2)
                payload = model.call_args.args[1]
                self.assertEqual(payload['source'], quality.source_facts(row))
                self.assertEqual(payload['previous_draft'], bad)
                self.assertIn(hint, payload['editor_feedback'])
                cursor = Mock(rowcount=1)
                cursor.fetchone.return_value = None
                stamp = row['published_at']
                with patch('news_hourly_digest.queue_or_send', return_value=True) as queue:
                    self.assertTrue(_queue_general_bulletin(cursor, row, result, datetime.fromisoformat(stamp),
                                                           stamp, translation_only=True))
                expected = '📰 ' + good['title_he'] + ('\n\n' + good['summary_he'] if good['summary_he'] else '')
                self.assertEqual(telegram_text(queue.call_args.args[4]), telegram_text(expected))

    def test_wire_and_review_checks_see_both_terms_through_bidi_controls(self, model, peers):
        for row, bad in ((SALES, 'נתוני המכירות בנovember, לפי הלשכה'),
                         (OUTPUT, f'דווח על ניצולת{LRI}产能{PDI}: 76.7%')):
            with self.subTest(source=row['title']):
                self.assertFalse(quality.public_headline_complete(row['title'], bad))
                wire = telegram_text(bad)
                self.assertFalse(quality.public_headline_complete(row['title'], wire))
                self.assertEqual(message_reason(row, wire), UNGROUNDED)
                self.assertFalse(quality.terminology_grounded(draft(OUTPUT_HE, wire), quality.source_facts(row)))
        model.assert_not_called()

    def test_disabled_repair_rejects_without_an_extra_call(self, model, peers):
        os.environ['TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED'] = 'false'
        model.return_value = draft(f'המכירות נותרו ללא שינוי בנ{LRI}ovember,{PDI} לפי הלשכה')
        with self.assertRaisesRegex(ValueError, 'news_public_translation_incomplete'):
            quality.analyze_one(SALES)
        model.assert_called_once()
        peers.assert_not_called()

    def test_second_broken_draft_is_terminal_even_after_moving_to_summary(self, model, peers):
        os.environ['TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED'] = 'true'
        model.side_effect = [draft('דווח על ניצולת产能: 76.7%'), draft(OUTPUT_HE, f'ניצולת{LRI}产能{PDI}: 76.7%')]
        with self.assertRaisesRegex(ValueError, 'news_quality_rejected:public_translation_repair_exhausted'):
            quality.analyze_one(OUTPUT)
        self.assertEqual(model.call_count, 2)
        peers.assert_not_called()

    def test_legitimate_names_months_codes_and_fx_pass_unchanged(self, model, peers):
        for source, title in (
            ('US PMI in November according to S&P Global', 'נתוני מדד מנהלי הרכש בארה״ב בנובמבר (November) לפי S&P Global'),
            ('USD/JPY falls after PMI data', 'הדולר נחלש מול הין בצמד USD/JPY בעקבות נתוני ה־PMI'),
            ('China industrial production: 比亚迪 capacity utilization rose', 'בסין עלתה ניצולת כושר הייצור של 比亚迪'),
            ('US GDP: November update for NOV and BRK.B', f'עדכון התוצר בארה״ב ל{LRI}NOV{PDI} ול־BRK.B בנובמבר'),
        ):
            with self.subTest(title=title):
                row = market(source)
                model.reset_mock()
                model.return_value = draft(title)
                result = quality.analyze_one(row)
                model.assert_called_once()
                self.assertEqual(result['title_he'], title)
                self.assertIsNone(message_reason(row, telegram_text(title)))
