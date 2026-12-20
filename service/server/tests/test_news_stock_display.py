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


@pytest.mark.parametrize('title,expected', [
    ('Firm Adjusts Price Target on XYZ to $82.50 From $88, Maintains Buy Rating', 'target_down'),
    ('Firm Adjusts XYZ PT to $125 From $100, Keeps Sell Rating', 'target_up'),
    ('Firm Raises XYZ Price Target From $20 To $21', 'target_up'),
    ('Firm Downgrades XYZ to Neutral From Buy, Price Target is $40', 'rating_down'),
    ('Firm Upgrades XYZ to Buy From Neutral, Cuts Price Target to $40 From $45', 'analyst_mixed'),
    ('Firm Upgrades XYZ to Buy From Neutral, Raises Price Target to $46 From $45', 'both_up'),
    ('Firm Initiates XYZ at Buy With $55 Price Target', 'initial_up'),
    ('Firm Adjusts XYZ PT to €45 From $40', 'unclear'),
    ('Firm Raises Price Target on XYZ to $40 From $45', 'unclear'),
    ('Firm May Raise XYZ Price Target to $45 From $40', 'unclear'),
    ('Firm Adjusts Price Target on Other (ABC) to $86 From $80', 'unclear'),
    ('Firm Adjusts Price Target on XYZ to $86 From $80 and Raises ABC Price Target', 'unclear'),
    ('XYZ upgrades its software', 'unclear'),
    ('Bank (XYZ) Adjusts Price Target on Other to $10 From $12', 'unclear'),
    ('Firm Downgrades XYZ to Buy From Sell', 'unclear'),
    ('Firm Downgrades XYZ to Outperform From Underperform', 'unclear'),
    ('Firm Upgrades XYZ to Underweight From Overweight', 'unclear'),
    ('Firm Downgrades XYZ From Sell To Strong Buy', 'unclear'),
    ('Firm Upgrades XYZ From Equal-Weight To Overweight', 'rating_up'),
    ('Firm Downgrades XYZ to Underperform From Neutral', 'rating_down'),
    ('Firm Upgrades XYZ to Neutral From Overweight', 'unclear'),
    ('Firm Downgrades XYZ to Market Perform From Outperform', 'rating_down'),
    ('Bank (xyz) Adjusts Price Target on Other to $10 From $12', 'unclear'),
    ('Firm Adjusts Price Target on Other ($abc) to $12 From $10', 'unclear'),
])
def test_analyst_source_actions(title, expected):
    assert display_impact(story(title), {'XYZ'}, 'unclear') == expected


def test_analyst_no_second_label_or_model_hint():
    from news_stock_display import review_symbol
    from telegram_topics import with_stock_impact
    row = story('Firm Adjusts XYZ PT to $30 From $40')
    assert review_symbol(row) is None
    text = _stock_broadcast_alert_message(row)
    assert text.count('🔴 הורדת מחיר יעד') == 1
    assert with_stock_impact(text, None) == text
    assert display_impact(dict(row, verified_tickers_json='["XYZ","AAA"]'), {'XYZ'}, None) is None


def test_relay_tag_is_not_actor_evidence():
    row = dict(story('XYZ secures a patent $XYZ|FJ'), _impact_review='positive|secures a patent')
    assert display_impact(row, {'XYZ'}, None) == 'positive'
    assert display_impact(dict(row,title='Other secures a patent $XYZ|FJ'), {'XYZ'}, None) is None
    assert display_impact(dict(row,title='XYZ secures a patent $ABC|FJ'), {'XYZ'}, None) is None


def test_report_trend_uses_same_period_operations_only():
    from sec_intelligence import _report_direction
    a = dict(start='2026-01-01', end='2026-03-31', value=125,
             previous=dict(start='2025-01-01', end='2025-03-31', value=100))
    b = dict(a, value=80)
    assert _report_direction(dict(revenue=a, operating_income=a)) == 'report_up'
    assert _report_direction(dict(revenue=a, operating_income=b)) == 'report_mixed'
    assert _report_direction(dict(revenue=b, operating_income=b, cash=a)) == 'report_down'
    assert _report_direction(dict(revenue=a, current_debt=b)) is None
    assert _report_direction(dict(revenue=a, operating_income=dict(b,start='2025-10-01'))) is None
