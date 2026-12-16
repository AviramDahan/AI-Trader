"""Synthetic analyst translations. No native model, database, or delivery."""
import os
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import news_quality as quality
from news_pipeline import _watchlist_alert_message
from news_public_facts import message_reason, UNGROUNDED
from telegram_presentation import LRI, PDI, telegram_text


def draft(title, summary=''):
    return dict(title_he=title, summary_he=summary, interpretation_he='')


SOURCE = 'Atlas rates Cedar & Company (SYN) Equalweight with a $52 price target'
TITLE = 'אטלס נותנת ל-Cedar & Company דירוג Equalweight עם מחיר יעד של 52 דולר'
ROW = dict(id=7, scope='watchlist', ticker='SYN', title=SOURCE, headline_only=True)


@patch.dict(os.environ, AI_TRADER_CLOUD='false', AI_TRADER_OPERATION_MODE='news_only',
            STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED='true',
            STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED='false',
            TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED='true',
            TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED='false')
@patch('news_quality.recent_events', return_value=[])
@patch('scanner_engine._ollama_json')
class TestPriceTargetTranslation(TestCase):
    def test_bad_draft_is_corrected_before_telegram_formatting(self, model, peers):
        broken = TITLE.replace('מחיר', 'מחPKG')
        wire = telegram_text(_watchlist_alert_message(dict(ROW, title_he=broken)))
        self.assertIn(f'מח{LRI}PKG{PDI} יעד', wire)
        model.side_effect = [draft(broken), draft(TITLE)]
        result = quality.analyze_one(ROW)
        self.assertEqual(model.call_count, 2)
        payload = model.call_args.args[1]
        self.assertEqual(payload['previous_draft'], draft(broken))
        self.assertEqual(payload['source']['title'], SOURCE)
        self.assertIn('מחיר יעד', payload['editor_feedback'])
        self.assertEqual(telegram_text(_watchlist_alert_message({**ROW, **result})),
                         telegram_text('SYN · ' + TITLE))

    def test_isolates_cannot_hide_a_broken_word_or_trigger_unbounded_repair(self, model, peers):
        broken = TITLE.replace('מחיר', f'מח{LRI}PKG{PDI}')
        self.assertFalse(quality.public_headline_complete(SOURCE, broken))
        self.assertFalse(quality.terminology_grounded(draft(broken), ROW))
        self.assertEqual(message_reason(ROW, telegram_text(broken)), UNGROUNDED)
        model.side_effect = [draft(broken), draft(broken)]
        with self.assertRaisesRegex(ValueError, 'news_quality_rejected:public_translation_repair_exhausted'):
            quality.analyze_one(ROW)
        self.assertEqual(model.call_count, 2)
        peers.assert_not_called()

    def test_summary_is_checked_even_without_optional_factual_gate(self, model, peers):
        title = 'אטלס נותנת ל-Cedar דירוג Equalweight'
        model.side_effect = [draft(title, 'מחXYZ היעד הוא 52 דולר'), draft(title, 'מחיר היעד הוא 52 דולר')]
        result = quality.analyze_one(dict(ROW, headline_only=False))
        self.assertEqual(model.call_count, 2)
        self.assertEqual(result['summary_he'], 'מחיר היעד הוא 52 דולר')

    def test_real_symbols_and_mixed_language_are_not_rewritten_or_retried(self, model, peers):
        for symbol, title in (
            ('PKG', 'אטלס מעניקה ל-PKG דירוג Equalweight עם מחיר יעד של 52 דולר'),
            ('PKG', f'מחיר היעד למניית {LRI}PKG{PDI} הוא 52 דולר'),
            ('BRK.B', 'מחיר יעד של $52 למניית BRK.B לפי Atlas Research'),
            ('SYN', TITLE),
        ):
            with self.subTest(symbol=symbol, title=title):
                row = dict(ROW, ticker=symbol, title=SOURCE.replace('SYN', symbol))
                model.reset_mock()
                model.return_value = draft(title)
                result = quality.analyze_one(row)
                model.assert_called_once()
                self.assertEqual(result['title_he'], title)
                self.assertEqual(telegram_text(_watchlist_alert_message({**row, **result})),
                                 telegram_text(f'{symbol} · {title}'))
