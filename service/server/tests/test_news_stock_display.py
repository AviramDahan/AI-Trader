import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from news_pipeline import _stock_broadcast_alert_message
from news_stock_display import display_impact


@pytest.fixture(autouse=True)
def public(monkeypatch):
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
