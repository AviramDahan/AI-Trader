import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from news_pipeline import _stock_broadcast_alert_message
from news_stock_display import display_impact


@pytest.fixture(autouse=True)
def public(monkeypatch):
    monkeypatch.setenv('AI_INFERENCE_MODE', 'ollama_first')
    monkeypatch.setenv('AI_OPENROUTER_FALLBACK_ENABLED', 'false')
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED', 'true')
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED', 'false')
    monkeypatch.setenv('TELEGRAM_STOCK_IMPACT_LABELS_ENABLED', 'true')


def story(title, ticker='XYZ'):
    return dict(title=title, ticker=ticker, scope='universe', impact='unclear',
                verified_tickers_json=json.dumps([ticker]), title_he='עדכון החברה',
                summary_he='', headline_only=True)


@pytest.mark.parametrize('ticker,title,expected', [
    ('ABBV', 'AbbVie (ABBV) Reports Positive Phase 3 Results In Hidradenitis Suppurativa', 'positive'),
    ('META', 'Meta loses UK court challenge over revenue penalty rules', 'negative'),
    ('SLB', 'SLB sees margins at the low end of guidance', 'negative'),
    ('XYZ', 'Example (XYZ) announces negative Phase II trial results', 'negative'),
    ('XYZ', 'XYZ raises full-year earnings guidance', 'positive'),
    ('XYZ', 'XYZ cuts revenue forecast', 'negative'),
    ('XYZ', 'XYZ wins a $200 million contract', 'positive'),
    ('XYZ', 'XYZ misses earnings estimates, shares rise', 'mixed'),
    ('XYZ', 'XYZ beats profit estimates, cuts guidance', 'mixed'),
    ('XYZ', 'XYZ reports positive phase 3 results but misses safety goals', 'unclear'),
    ('XYZ', 'XYZ may win a contract', 'unclear'),
    ('XYZ', 'XYZ announces earnings date', 'unclear'),
    ('XYZ', 'XYZ shares rise 12%', 'unclear'),
    ('XYZ', 'XYZ rival wins a contract', 'unclear'),
    ('XYZ', 'OtherCo wins a contract $XYZ', 'unclear'),
    ('XYZ', 'XYZ did not receive FDA approval', 'unclear'),
    ('XYZ', 'XYZ raises spending guidance', 'unclear'),
    ('XYZ', 'XYZ expects positive phase 3 results', 'unclear'),
])
def test_evidence(ticker, title, expected):
    assert display_impact(story(title, ticker), {ticker}, 'unclear') == expected


def test_no_overrides_or_cross_issuer_inference(monkeypatch):
    row = story('XYZ cuts guidance')
    for known in ('positive', 'negative', 'mixed', 'neutral'):
        assert display_impact(row, {'XYZ'}, known) == known
    for changes in (dict(verified_tickers_json='["XYZ","ABC"]'), dict(verified_tickers_json='bad'),
                    dict(scope='position'), dict(title='Update', title_he='XYZ cuts guidance')):
        assert display_impact({**row, **changes}, {'XYZ'}, None) is None
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED', 'false')
    assert display_impact(row, {'XYZ'}, None) is None


@pytest.mark.parametrize('title,marker', [('XYZ wins a new contract', '🟢'), ('XYZ loses appeal', '🔴')])
def test_direct_notice(monkeypatch, title, marker):
    row = story(title)
    assert _stock_broadcast_alert_message(row).count(marker) == 1
    assert row['impact'] == 'unclear'
    monkeypatch.setenv('TELEGRAM_STOCK_IMPACT_LABELS_ENABLED', 'false')
    assert marker not in _stock_broadcast_alert_message(row)

@pytest.mark.parametrize('event,expected', [
    ('raises quarterly dividend by 5%', 'positive'),
    ('announces first dividend', 'positive'),
    ('raises dividend to avoid a cash crisis', 'unclear'),
    ('initiates a quarterly cash dividend', 'positive'),
    ('suspends its dividend', 'negative'),
    ('cuts its annual dividend', 'negative'),
    ('maintains quarterly dividend at $0.50', 'neutral'),
    ('declares quarterly dividend of $0.60 per share, up from $0.50', 'positive'),
    ('sets quarterly dividend from $0.50 to $0.40 per share', 'negative'),
    ('sets quarterly dividend from $0.50 to $0.500', 'neutral'),
    ('raises quarterly dividend from $0.50 to $0.40', 'unclear'),
    ('sets quarterly dividend from $0.50 to €0.60', 'unclear'),
    ('raises dividend yield forecast', 'unclear'),
    ('may cut its dividend', 'unclear'),
    ('announces quarterly dividend for Q4', 'unclear'),
    ('cuts dividend but beats expectations', 'unclear'),
    ('increases dividend payout ratio', 'unclear'),
])
def test_dividend(event, expected):
    assert display_impact(story('XYZ '+event), {'XYZ'}, 'unclear') == expected


def test_public_review_one_call(monkeypatch):
    import news_quality
    import scanner_engine
    from unittest.mock import Mock
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', 'true')
    monkeypatch.setattr(news_quality, '_public_duplicate', lambda *args: 0)
    model = Mock(return_value=dict(title_he='החברה קיבלה אישור לשווק את התרופה',
                                   summary_he='', interpretation_he='',
                                   impact_review='positive|receives marketing authorization for its drug'))
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    row = dict(story('XYZ receives marketing authorization for its drug'), id=12)
    result = news_quality.translate_public_news(row, explain=True)
    assert model.call_count == 1
    assert 'impact_review' in model.call_args.kwargs['schema']['properties']
    assert 'sentiment' not in result and 'impact_review' not in result
    assert display_impact({**row, **result}, {'XYZ'}, None) == 'positive'


@pytest.mark.parametrize('title,review,expected', [
    ('XYZ abandons its lead drug', 'negative|abandons its lead drug', 'negative'),
    ('XYZ abandons its lead drug', 'positive|abandons its lead drug', 'unclear'),
    ('XYZ announces a dividend', 'positive|announces a dividend', 'unclear'),
    ('XYZ opens a factory', 'positive|wins a contract', 'unclear'),
    ('XYZ stock jumps', 'positive|stock jumps', 'unclear'),
    ('XYZ wins appeal', 'negative|wins appeal', 'positive'),
    ('Rival wins license $XYZ', 'positive|wins license $XYZ', 'unclear'),
    ('XYZ receives marketing authorization', 'positive|receives marketing', 'unclear'),
    ('XYZ misses revenue estimates', 'positive|misses revenue estimates', 'negative'),
])
def test_review_is_bound_to_original_event(title, review, expected):
    row = dict(story(title), _impact_review=review)
    assert display_impact(row, {'XYZ'}, 'unclear') == expected


def test_dividend_excerpt_requires_same_issuer_and_frequency():
    row = story('XYZ declares quarterly dividend')
    for source, expected in [
        ('XYZ declares quarterly dividend of $0.25 per share, down from $0.30.', 'negative'),
        ('XYZ declares annual dividend of $0.25 per share, down from $0.30.', 'unclear'),
        ('ABC declares quarterly dividend of $0.25 per share, down from $0.30.', 'unclear'),
    ]:
        row['source_facts_json'] = json.dumps(dict(source_excerpt=source))
        assert display_impact(row, {'XYZ'}, 'unclear') == expected


@pytest.mark.parametrize('enabled,expect_field', [('true', True), ('false', False)])
def test_missing_optional_hint_never_rejects_translation(monkeypatch, enabled, expect_field):
    from unittest.mock import Mock
    import news_quality
    import scanner_engine
    monkeypatch.setenv('TELEGRAM_STOCK_IMPACT_LABELS_ENABLED', enabled)
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', 'true')
    monkeypatch.setattr(news_quality, '_public_duplicate', lambda *args: 0)
    model = Mock(return_value=dict(title_he='החברה פתחה מפעל', summary_he='', interpretation_he=''))
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    result = news_quality.translate_public_news(dict(story('XYZ opens a factory'), id=12), explain=True)
    assert ('impact_review' in model.call_args.kwargs['schema']['properties']) == expect_field
    assert model.call_count == 1 and '_impact_review' not in result
