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

    def test_inventory_spelling_and_stacked_units_repaired_only_from_source(self, model, peers):
        wire = 'EIA CRUDE CUSHING INVENTORIES ACTUAL -0.321M (FORECAST -, PREVIOUS -0.512M)'
        rendered = quality.analyze_one(market(wire))
        model.assert_not_called()
        self.assertIn('ירידה של 0.321 מיליון חביות', rendered['title_he'])
        self.assertIn('ירידה של 0.512 מיליון חביות', rendered['title_he'])
        # A non-echo excerpt still needs the same source-only model repair.
        cushing = market(wire, 'Inventories fell by 0.321 million barrels at Cushing.')
        recap = market('#OOTT | US crude oil inventories -2.111M', 'Distillates +731K; Gasoline +1.123M')
        title = 'מלאי הנפט הגולמי ירד ב־2.111 מיליון חביות'
        for row, bad, good in (
            (cushing, draft('מלאי הנפט בקושינג ירד ב־0.321 מיליוןות חביות'),
             draft('מלאי הנפט בקושינג ירד ב־0.321 מיליון חביות')),
            (recap, draft(title, f'תזקיקים: {LRI}731K+{PDI} מיליון, בנזין: 1.123M+ מיליון'),
             draft(title, 'תזקיקים: עלייה של 731 אלף חביות, בנזין: עלייה של 1.123 מיליון חביות')),
        ):
            with self.subTest(source=row['title']):
                model.reset_mock()
                replies = iter((bad, good))

                def respond(*args, schema, **kwargs):
                    # Macro and General request different optional commentary fields.
                    answer = next(replies)
                    return {key: answer.get(key, '') for key in schema['properties']}

                model.side_effect = respond
                result = quality.analyze_one(row)
                self.assertEqual(model.call_count, 2)
                payload = model.call_args.args[1]
                self.assertEqual(payload['source'], quality.source_facts(row))
                self.assertIn('Do not convert', payload['editor_feedback'])
                self.assertEqual((result['title_he'], result['summary_he']), (good['title_he'], good['summary_he']))

    def test_inventory_retry_cannot_drop_k_and_keep_million(self, model, peers):
        row = market('#OOTT | US inventory report', 'Distillates +731K')
        for facts in ('true', 'false'):
            with self.subTest(require_facts=facts):
                os.environ['TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED'] = facts
                model.reset_mock()
                model.side_effect = [dict(draft('מלאי התזקיקים עלה ב־731K+ מיליון'), interpretation_he=''),
                                     dict(draft('מלאי התזקיקים עלה ב־731 מיליון חביות'), interpretation_he='')]
                with self.assertRaisesRegex(ValueError, 'news_quality_rejected:public_translation_repair_exhausted'):
                    quality.analyze_one(row)
                self.assertEqual(model.call_count, 2)
                peers.assert_not_called()

    def test_inventory_controls_on_wire_and_literal_scale_comparison(self, model, peers):
        row = market('#OOTT | Gasoline +1.123M, Cushing -258K')
        title = 'פורסמו נתוני מלאי הנפט השבועיים'
        for bad in ('0.321 מיליוןות', '258K- מיליון', '1.123M+ מיליון', '258K מיליון'):
            wire = telegram_text(title + ': ' + bad)
            self.assertFalse(quality.public_headline_complete(row['title'], wire))
            self.assertEqual(message_reason(row, wire), UNGROUNDED)
        for bad in ('בנזין: 1.123 אלף', 'קושינג: 258 מיליון', 'קושינג: 258M-'):
            self.assertFalse(quality.terminology_grounded(draft(title, bad), quality.source_facts(row)))
        for good in ('בנזין: 1.123 מיליון, קושינג: 258 אלף', 'בנזין: 1.123M+, קושינג: 258K-'):
            self.assertTrue(quality.terminology_grounded(draft(title, good), quality.source_facts(row)))
        self.assertTrue(quality.terminology_grounded(draft(title, 'מלאי הנפט גדל ב־2 מיליון'),
                                                    dict(title='EIA Crude stocks +2M (prior +2K)')))
        model.assert_not_called()
