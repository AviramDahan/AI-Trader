import json
from unittest.mock import Mock

import pytest

from news_stock_display import display_impact
from news_hourly_digest import _impact_article, render


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k,v in dict(AI_INFERENCE_MODE='ollama_first', AI_OPENROUTER_FALLBACK_ENABLED='false',
                    AI_TRADER_OPERATION_MODE='news_only', TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED='true',
                    TELEGRAM_STOCK_IMPACT_LABELS_ENABLED='true', STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED='false',
                    STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED='true').items():
        monkeypatch.setenv(k, v)


def story(title, excerpt=''):
    return dict(id=9, scope='universe', title=title, company='Acme', verified_tickers_json='["XYZ"]',
                analysis_status='analyzed', sentiment='unclear', source_facts_json=json.dumps({'source_excerpt': excerpt}))


@pytest.mark.parametrize('title,hint,expected', [
    ('Court Rejects Acme’s Attempt to Dismiss Consumer Fraud Case', 'negative|Rejects Acme’s Attempt to Dismiss Consumer Fraud Case', 'negative'),
    ('Court Rejects Acme’s Attempt to Dismiss Consumer Fraud Case', 'positive', None),
    ('Court Dismisses Fraud Lawsuit Against Acme', 'positive', 'positive'),
    ('Court Dismisses Fraud Lawsuit Against Rival', 'positive', None),
    ('Court Rejects Other’s Attempt to Dismiss Consumer Fraud Case', 'negative', None),
    ('Court Might Dismiss Fraud Lawsuit Against Acme', 'positive', None),
    ('FDA clears Acme’s vials for bloodstream infection detection', 'positive', 'positive'),
    ('FDA rejects Acme’s application for Drug A', 'negative', 'negative'),
    ('FDA rejects Acme’s application for Drug A', 'positive', None),
    ('FDA clears Acme’s device but issues a warning', 'positive', None),
    ('Acme Stocks Edge Lower as 2027 Revenue Outlook Trails Estimates', 'negative', 'negative'),
    ('Acme Stocks Edge Lower as 2027 Revenue Outlook Trails Estimates', 'positive', None),
    ('Acme Stock Rises 8% After Q2 Earnings Miss Estimates', 'positive', None),
    ('Acme Stock Rises 8% After Q2 Earnings Miss Estimates', 'negative', 'negative'),
    ('Acme Stock Falls 5%', 'negative', None),
    ('Acme Stock Falls 5% After Other Misses Estimates', 'negative', None),
    ('Acme Stock Slips As Q2 Results Clash With Sales Decline', 'negative', 'negative'),
    ('Acme Revenue Rises but Profit Falls', 'mixed', 'mixed'),
    ('Acme Revenue Rises but Profit Falls', 'positive', None),
    ('Acme wins a license', 'positive', 'positive'),
    ('Court Rejects Acme’s Attempt to Dismiss Consumer Fraud Case $XYZ|FJ', 'negative', 'negative'),
    ('Court Rejects Acme’s Attempt to Dismiss Consumer Fraud Case $MNO|FJ', 'negative', None),
    ('FDA clears Acme’s device after recall', 'positive', None),
    ('Acme loses a license', 'positive', None),
    ('Acme just announced a meeting', 'negative', None),
    ('Acme acquisition to undergo regulatory review', 'neutral', None),
    ('Acme is considering a factory', 'positive', None),
])
def test_context(title, hint, expected):
    hint = hint if '|' in hint else hint + '|' + title
    assert display_impact(dict(story(title), _impact_review=hint), {'XYZ'}, None) == expected


@pytest.mark.parametrize('single', [True, False])
def test_same_translation_to_render(monkeypatch, single):
    from datetime import datetime, timezone
    import news_quality
    import scanner_engine
    sentence = 'Acme secured a new manufacturing license.'
    row = story('Acme provides a business update', sentence)
    model = Mock(return_value=dict(title_he='אקמי מסרה עדכון עסקי', summary_he='אקמי קיבלה רישיון ייצור חדש.',
                                  interpretation_he='', impact_review='positive|' + sentence))
    monkeypatch.setattr(news_quality, '_public_duplicate', lambda *args: 0)
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    result = news_quality.translate_public_news(row, explain=True)
    assert model.call_count == 1
    assert 'impact_review' in model.call_args.kwargs['schema']['properties']
    article = dict(tickers=['XYZ'], title=result['title_he'], impact_review=result['_impact_review'])
    for source, marker in [(row, '🟢'), (story(row['title'], 'Other secured a new manufacturing license.'), '⚪'),
                           (story(row['title'], sentence+' Acme lost a contract.'), '⚪'),
                           (story('Acme lost its license', sentence), '⚪')]:
        item = _impact_article(source, article, 'market_news', False, 'Acme')
        text = render('hourly', datetime.now(timezone.utc), [item], single=single)
        assert marker in text and sentence not in text
    assert 'sentiment' not in result
