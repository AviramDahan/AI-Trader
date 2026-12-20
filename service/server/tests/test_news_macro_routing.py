from unittest.mock import Mock

import pytest

from news_hourly_digest import _route
from news_macro_routing import is_macro_story, notice_is_macro
from telegram_topics import thread_id_for_event


@pytest.mark.parametrize('title', [
    'US core CPI rose 0.3% in November',
    'U.S. NOV CPI YEAR-OVER-YEAR +3.7% (CONSENSUS +3.7%)',
    '❗ US INITIAL JOBLESS CLAIMS ACTUAL 193K (FORECAST 193.5K, PREVIOUS 181K) $MACRO|FJ',
    'US CONTINUED JOBLESS CLAIMS ACTUAL 1.661M (FORECAST 1.71M, PREVIOUS 1.730M) $MACRO|FJ',
    'Euro Area Producer Price Index November: 1.2%',
    'French CPI rose 1.1% in November',
    'US Treasury yields rise following payrolls report',
    'Russian central bank forecasts inflation of 7%',
    'BoJ likely cautious of back-to-back rate hikes - sources',
    'USD/JPY rises above 150',
    'Japanese yen weakens against the US dollar',
    'IMF lowers its forecast for Chinese GDP growth',
    'Venezuela finance minister expects inflation to reach 80%',
    'Switzerland Unemployment Rate SA Nov: 3.1% (est 3.1%; prev 3.1%)',
    'Sweden Budget Balance (SEK) Oct: 29.6B (prev-14.5B)',
    'US Univ. Of Michigan Sentiment Dec 2026 P: 62.4 (est 60.2; prev 59.1)',
])
def test_macro_topic_recognizes_primary_source_subject(title):
    assert is_macro_story({'title': title})


@pytest.mark.parametrize('title', [
    'Adobe forecasts higher sales in Japan after acquiring Nova',
    'Microsoft shares rally after US CPI report',
    'Tesla raises prices in China',
    'FedEx raises its annual outlook',
    'ECB approves Example Bank acquisition',
])
def test_stock_or_issuer_news_keeps_its_destination(title):
    assert not is_macro_story({'title': title})


def test_durable_single_story_and_direct_route_bind_exact_source(monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE','news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID','212')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID','21')
    row = dict(title='Germany Factory Orders (Y/Y) Oct: -0.8% (est 3.1%; prev 3.3%)',
               content_hash='c'*20, provider='yahoo_priority')
    assert _route(row,'market_news','כותרת') == 'macro_news'
    assert _route(row,'watchlist_news','כותרת') == 'watchlist_news'
    conn=Mock()
    conn.execute.return_value.fetchone.return_value=row
    notice=dict(event_type='market_news',dedupe_key='market-news:13:'+'c'*20)
    assert notice_is_macro(conn,notice)
    assert not notice_is_macro(conn,{**notice, 'dedupe_key':'market-news:13:'+'d'*20})
    assert thread_id_for_event('macro_news') == 212
    monkeypatch.delenv('TELEGRAM_MACRO_NEWS_THREAD_ID')
    assert thread_id_for_event('macro_news') is None


@pytest.mark.parametrize('title,expected', [
    ('NY Fed Accepts $16.918 Bln Of $16.918 Bln Submitted To SRF', 'macro_news'),
    ('Federal Reserve accepts $3.2 billion of $4 billion submitted to Standing Repo Facility', 'macro_news'),
    ('19 Counterparties Takes $242 Mln At Fed Reverse Repo (prev $350 Mln, 1 Bid)', 'macro_news'),
    ('NY Fed May Accept $16.918 Bln Of $16.918 Bln Submitted To SRF', 'market_news'),
    ('NY Fed Opens SRF Window With A Maximum Size Of $100 Billion', 'market_news'),
    ('Example Capital Accepts $4 Billion Of $4 Billion Submitted To Repo Facility', 'market_news'),
    ('US Crude Oil Futures Settle At $82.40/Bbl, Down 68 Cents, 0.82 Pct', 'market_news'),
])
def test_repo_outcomes_use_original_source_for_macro_destination(monkeypatch, title, expected):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    row = {'title': title, 'content_hash': 'c' * 20, 'provider': 'telegram_channels'}
    assert _route(row, 'market_news', 'Translated title without routing terms') == expected
    assert _route(row, 'watchlist_news', 'Translated title without routing terms') == 'watchlist_news'

    conn = Mock()
    conn.execute.return_value.fetchone.return_value = row
    notice = {'event_type': 'market_news', 'dedupe_key': 'market-news:13:' + 'c' * 20}
    assert notice_is_macro(conn, notice) is (expected == 'macro_news')


def test_macro_forecast_headline_requires_its_actual_forecast():
    from news_quality import public_headline_complete

    headline = 'SNB sees 2026 Swiss GDP growth at 1.7% (previously 1.5-2.0%)|FJ'
    assert not public_headline_complete(headline, 'בנק שוויץ צופה צמיחתה של התמ')
    assert not public_headline_complete(headline, 'בנק שווייץ צופה צמיחה של 2.0%')
    assert public_headline_complete(headline, 'בנק שווייץ צופה צמיחה של 1.7% ב-2026')
    assert public_headline_complete('SNB sees inflation at -0.5%',
                                    'בנק שווייץ צופה אינפלציה של 0.5%-')
    assert not public_headline_complete('SNB sees inflation at -0.5%',
                                        'בנק שווייץ צופה אינפלציה של 0.5%')
