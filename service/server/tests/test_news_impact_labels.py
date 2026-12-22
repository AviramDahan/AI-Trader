import json
from datetime import datetime, timezone

import pytest

from news_hourly_digest import _impact_article, render
from news_pipeline import _notification_subject


@pytest.fixture(autouse=True)
def public(monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_STOCK_IMPACT_LABELS_ENABLED', 'true')
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED', 'true')
    monkeypatch.setenv('STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED', 'false')


def notice(title, company, ticker, hint, single):
    row = dict(scope='universe', title=title, sentiment='unclear', analysis_status='analyzed',
               verified_tickers_json=json.dumps([ticker]))
    article = dict(title='כותרת', tickers=[ticker], impact_review=hint)
    item = _impact_article(row, article, 'market_news', False, company)
    return render('hourly', datetime.now(timezone.utc), [item], single=single)


@pytest.mark.parametrize('single', [True, False])
@pytest.mark.parametrize('ticker,company,title,direction,expected', [
    ('RTX', 'RTX', 'RTX Awarded $692.4 Million Army Contract Modification', 'positive', '🟢'),
    ('INCY', 'Incyte', 'Incyte Reports Mixed Phase 3 Trial Results for Opzelura in Hidradenitis Suppurativa', 'mixed', 'השפעה מעורבת'),
    ('XYZ', 'Example', 'Example Reports Mixed Phase II Clinical Trial Results', 'positive', 'השפעה מעורבת'),
    ('XYZ', 'Example', 'Example Announces Mixed Phase 2 Study Results for Drug A', '', 'השפעה מעורבת'),
    ('XYZ', 'Example', 'Example Was Awarded a $3.5 Billion Navy Contract Extension', 'positive', '🟢'),
    ('XYZ', 'Example', 'Example Awarded $25M Government Contract', 'positive', '🟢'),
    ('XYZ', 'Example', 'Example secures a patent', 'positive', '🟢'),
    ('XYZ', 'Example', 'Example abandons its lead drug', 'negative', '🔴'),
    ('XYZ', 'Example', 'Example abandons its lead drug', 'positive', 'לא ברורה'),
    ('XYZ', 'Example', 'Example reports mixed phase 3 trial results but beats sales estimates', 'positive', 'לא ברורה'),
    ('XYZ', 'Example', 'Example may be awarded a $20 million contract', 'positive', 'לא ברורה'),
    ('XYZ', 'Example', 'Example Awarded $30 Million Army Contract to Other', 'positive', 'לא ברורה'),
    ('XYZ', 'Example', 'Example Awarded $0 Million Army Contract', 'positive', 'לא ברורה'),
    ('XYZ', 'Example', 'Other reports mixed phase 3 results', 'mixed', 'לא ברורה'),
    ('XYZ', 'Example', 'Other secured a patent $XYZ', 'positive', 'לא ברורה'),
    ('XYZ', 'Example', 'Example to discuss its upcoming meeting', 'positive', 'לא ברורה'),
    ('XYZ', 'Example', 'Example acquisition enters regulatory review', 'positive', 'לא ברורה'),
])
def test_source_impact(ticker, company, title, direction, expected, single):
    hint = direction + '|' + title if direction else ''
    assert expected in notice(title, company, ticker, hint, single)


@pytest.mark.parametrize('hint', [
    'positive|Example secures a different patent',
    'positive|Example secures',
    'negative|Example secures a patent',
    'positive|Other secures a patent',
    'positive|a patent',
])
def test_full_quote_requires_exact_source_and_polarity(hint):
    assert 'לא ברורה' in notice('Example secures a patent', 'Example', 'XYZ', hint, True)


@pytest.mark.parametrize('title,keep', [
    ('Reduced Serum Cell Culture Media Market Forecast to Grow from $378.07 Million (2026) to $585.90 Million by 2032, Profiling Thermo Fisher Scientific, Lonza, Sartorius & Other Key Players', False),
    ('Medical Devices Market Forecast to Reach $500 Billion by 2030, Featuring Thermo Fisher Scientific and Others', False),
    ('Thermo Fisher Scientific raises full year forecast', True),
    ('Thermo Fisher Scientific Wins Major Contract, Featuring a New Technology', True),
])
def test_sector_profile(title, keep):
    assert _notification_subject(dict(title=title), 'TMO', 'Thermo Fisher Scientific',
                                 watchlist=True, allow_question=True) is keep
