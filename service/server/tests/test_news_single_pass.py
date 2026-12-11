from unittest.mock import Mock

import pytest

from news_call_context import article
import news_quality as q
import scanner_engine
from test_news_stage_resume import cache


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED', 'true')
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED', 'false')
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', 'true')
    monkeypatch.setattr(q, '_public_duplicate', Mock(return_value=0))
    return dict(id=1, scope='market', published_at='2026-12-11T00:00:00Z',
                title='Cedar Industries signs $50 million supply agreement')


def test_exact_public_input_reuses_translation_but_not_comparison(cache, monkeypatch, public):
    def generate(prompt, payload, budget, **kwargs):
        assert budget == 1450 and 'interpretation_he' in kwargs['schema']['required']
        return dict(title_he='סידר חתמה על הסכם אספקה חדש', summary_he='',
                    interpretation_he='החוזה עשוי להגדיל את צבר ההזמנות של החברה.')
    model = Mock(side_effect=generate)
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    for i, title in enumerate((public['title'], public['title'], public['title'].replace('50','51')), 1):
        with article(i, str(i), ''):
            result = q.translate_public_news(dict(public, id=i, title=title), explain=True)
        assert result['id'] == i and result['interpretation_he']
    assert model.call_count == 2 and q._public_duplicate.call_count == 3


def test_bad_note_does_not_pollute_facts(monkeypatch, public):
    model = Mock(return_value=dict(title_he='סידר חתמה על הסכם אספקה חדש', summary_he='',
                                   interpretation_he='החוזה יוסיף 999 מיליון דולר.'))
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    result = q.translate_public_news(public, explain=True)
    assert not result['interpretation_he'] and model.call_count == 1


def test_fresh_material_news_and_older_slot(public):
    from news_pipeline import _prefer_fresh_public
    old = dict(public, published_at='2026-12-10T20:00:00Z')
    other = dict(public, title='Stocks investors should consider')
    fresh = dict(public, title='World Bank staff reached agreement on the first review of a credit facility')
    rows = [old, other, fresh]
    assert _prefer_fresh_public(None, rows, public['published_at'], False)[0] == fresh
    assert _prefer_fresh_public(None, rows, public['published_at'], True) == rows


def test_macro_shortcut_needs_same_topic_and_unchanged_facts(monkeypatch, public):
    from datetime import datetime, timezone
    from news_publication_receipts import already_sent_exact_market_source, evidence

    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-1004321')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '21')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '22')
    monkeypatch.setattr('news_events.control.state', lambda _: {'epoch': 2})
    item = dict(public, title='Federal Reserve raises interest rates by 25 basis points')
    receipt = evidence(item, item['title'], 'macro_news', (), 2)
    assert receipt
    monkeypatch.setattr('news_publication_receipts.history', lambda *_: [receipt])
    now = datetime(2026, 12, 11, 1, tzinfo=timezone.utc)
    assert already_sent_exact_market_source(None, item, now)
    changed = dict(item, title=item['title'].replace('25', '50'))
    assert not already_sent_exact_market_source(None, changed, now)
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '23')
    assert not already_sent_exact_market_source(None, item, now)
