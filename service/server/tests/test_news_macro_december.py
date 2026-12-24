"""Dec 17-23 QA. Reconstructed wire variants except where marked retained."""
from unittest.mock import Mock

import pytest

from news_hourly_digest import _route
from news_macro_routing import notice_is_macro
from news_publication_receipts import duplicate, evidence


@pytest.fixture(autouse=True)
def topics(monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-100123')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '77')


@pytest.mark.parametrize('title', [
    'Mastercard SpendingPulse: U.S. holiday retail sales rose 5.7% from Nov 1 to Dec 20',
    'US holiday retail sales rise 5.7% - Mastercard SpendingPulse',
    'Personal Income and Outlays, November 2026',
    'US Personal Consumption Expenditures Price Index MoM Nov 0.2%',
    "Thailand's domestic car sales rose 17% in November",
    'U.S. import prices rose 0.2% in November',
    'US Nov building permits 1.4M',
    'US pending home sales fell 1%',
    'EIA Natural Gas Storage Change (BCF) 18-Dec: -70 (Est -71, Prev -73)',
    'Fed funds futures price in 25 bps of cuts next year',
    '‼ BREAKING: UNIVERSITY MICHIGAN SENTIMENT FINAL ACTUAL 56.4 (FORECAST 55.8, PREVIOUS 55.7) $MACRO|FJ',
    'US Univ. Of Michigan Sentiment Dec F: 56.4 (est 55.8; prev 55.7)',
    'University of Michigan Sentiment Final December Report|FJ',
    'Thailand auto sales rise 17% on year in November on strong EV demand',
    'Dutch Unemployment Rate Nov 4.1%',
    'Philippines central bank holds interest rate at 4%',
    'Mainland Norway GDP Q3 0.3%',
    'US EIA Crude Oil Inventories -2.5M',
    'NY Fed Standing Repo Facility $2 billion',
    'US Reverse Repo $1 billion',
    'University of Michigan Consumer Sentiment Dec Final: 62.5',
    'South African PPI YoY Nov: 3.1%',
    'GfK German consumer climate index Jan: -17.3',
    'Bundesbank cuts German GDP forecast for 2027',
    'Banque de France sees inflation at 1.6% in 2027',
    'Bank of Italy raises growth forecast to 0.8%',
    'Norway Mainland GDP MoM Nov: +0.5%',
    'US Treasury buys back $2 billion of government bonds',
    'Brent crude futures settle at $95.44/bbl, down 1.17%',
    'WTI crude oil rises above $84 a barrel',
])
def test_macro_direct_and_digest(title):
    row = dict(title=title, published_at='2026-12-23T12:00:00Z', content_hash='1a')
    assert _route(row, 'market_news', 'עדכון') == 'macro_news'
    assert _route(row, 'stock_news', 'עדכון') == 'macro_news'
    assert _route(row, 'watchlist_news', 'עדכון') == 'watchlist_news'
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = row
    assert notice_is_macro(conn, dict(event_type='market_news', dedupe_key='market-news:7:1a'))


@pytest.mark.parametrize('title', [
    'Mastercard says its own holiday sales rose 5.7% in the US',
    'NY Fed Standing Repo Facility $2 billion expected',
    'US Reverse Repo $1 billion could push yields higher',
    'US EIA Crude Oil Inventories -2.5%',
    'Dutch Unemployment Rate Nov 4.1% could lift markets',
    'US vehicle sales rose 4% at Toyota',
    'US retail sales at Target rose 5%',
    'Toyota car sales in Thailand rose 17% in November',
    'Thailand Motor Corp announces car sales up 17%',
    'Brent Energy posts revenue of $84 million',
    'WTI Crude Oil Holdings announces $20 million offering',
    'Shares of Exxon rise after Brent crude settles at $80',
    'Bank of Italy approves bank merger',
    'University of Michigan Health agrees to a $20M deal',
    'Acme authorizes $5 billion buyback of bonds',
])
def test_not_a_release(title):
    assert _route(dict(title=title), 'market_news', 'US CPI 3%') == 'market_news'


def test_wire_identity_retains_period_units_metric_and_comparisons():
    def receipt(title, day=22):
        row = dict(title=title, published_at=f'2026-12-{day}T12:00:00Z')
        return evidence(row, title, 'macro_news', (), 1)
    title = 'German PPI YoY Nov: -1.1% (est -1.2%; prev -1.3%)'
    saved = receipt(title)
    assert saved
    repeat = 'Germany November PPI (Y/Y) Actual -1.10% (Forecast -1.2%, Previous -1.3%)'
    assert duplicate(receipt(repeat, 23), [saved])
    for old, new in [('Germany', 'France'), ('PPI', 'CPI'), ('Y/Y', 'M/M'),
                     ('November', 'October'), ('-1.10', '1.10'), ('-1.2', '-1.1'),
                     ('-1.3', '-1.0'), ('-1.10%', '-1.10B')]:
        assert not duplicate(receipt(repeat.replace(old, new)), [saved])
    assert not duplicate(receipt('Correction: ' + repeat), [saved])


@pytest.mark.parametrize('day,title', [
    (22, 'Mastercard SpendingPulse: U.S. Holiday Retail Sales Rise 5.7%, Fueled by Strong Tech Spending'),
    (23, 'US holiday retail sales rise 5.7%, says Mastercard SpendingPulse'),
    (23, 'Thailand auto sales rise 17% on year in November on strong EV demand'),
    (23, 'Personal Income and Outlays, November 2026'),
    (23, 'NYMEX WTI crude futures settle at $81.29 a barrel, down $3.05, 3.62%|FJ'),
    (23, 'Brent crude futures settle at $90.65/bbl, down $3.25, 3.46%|FJ'),
])
def test_retained_sources(day, title):
    row = dict(provider='yahoo_priority', title=title, published_at=f'2026-12-{day}T12:00:00Z')
    assert _route(row, 'market_news', 'עדכון') == 'macro_news'


def test_retained_holiday_survey_repeat_suppressed_but_details_and_new_data_survive():
    def receipt(title, day):
        row = dict(title=title, published_at=f'2026-12-{day}T12:00:00Z')
        return evidence(row, 'מכירות החגים בארה״ב עלו ב-5.7%', 'macro_news', ('MA',), 1)
    full = 'Mastercard SpendingPulse: U.S. Holiday Retail Sales Rise 5.7%, Fueled by Strong Tech Spending'
    short = 'US holiday retail sales rise 5.7%, says Mastercard SpendingPulse'
    assert duplicate(receipt(short, 23), [receipt(full, 22)])
    assert not duplicate(receipt(full, 23), [receipt(short, 22)])
    for changed in [short.replace('rise', 'fall'), short.replace('Mastercard', 'Other'),
                    short + ', including a separate reading of 5.7% for apparel']:
        assert not duplicate(receipt(changed, 23), [receipt(full, 22)])
