from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from news_hourly_digest import _route
from news_macro_routing import is_macro_story, notice_is_macro
from telegram_topics import thread_id_for_event
from test_earnings_news_routing import dispatch
from test_sec_public_editorial import isolated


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


@pytest.mark.parametrize('title', [
    'US Q3 retail sales $100B',
    '❗ UK RETAIL SALES YOY ACTUAL -0.6% (FORECAST 0.2%, PREVIOUS 1.3%) $MACRO|FJ',
    'BREAKING: 🇨🇦 Canada: October 2026 Core Retail Sales MoM +0.4%',
    "China's retail sales rose 3% in November",
    'U.S. Advance Monthly Retail Sales: +0.7%',
    'Polish retail sales YoY 4.2%',
    '🇯🇵 Japan Retail Sales (Y/Y): 2.3%',
    'Nov. Retail Sales Ex Autos (M/M): +0.2%',
    'Retail Sales Control Group: +0.5%',
    'IMF expects UK retail sales to grow 1%',
])
def test_retail_sales_release_routes_by_original_subject(title, monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    row = dict(title=title)
    assert _route(row, 'market_news', 'עדכון כלכלי') == 'macro_news'
    assert _route(row, 'stock_news', 'עדכון כלכלי') == 'macro_news'
    assert _route(row, 'watchlist_news', 'עדכון כלכלי') == 'watchlist_news'
    monkeypatch.delenv('TELEGRAM_MACRO_NEWS_THREAD_ID')
    assert _route(row, 'market_news', 'עדכון כלכלי') == 'market_news'


@pytest.mark.parametrize('title', [
    'Acme retail sales rose 5% this quarter',
    'Shares of Example rise after US retail sales data',
    'Retail Sales Ltd announces acquisition',
    '🇨🇦 Canada Goose reports retail sales growth',
])
def test_retail_mentions_in_company_news_do_not_move(title, monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    assert _route(dict(title=title), 'market_news', 'US Retail Sales +0.5%') == 'market_news'


_ICI = 'Total money market funds rose by $13.45b for week ended Dec. 23rd - ICI|FJ'


@pytest.mark.parametrize('title,expected', [
    (_ICI, True),
    ('Total money market fund assets decreased by $321 million for the week ended January 7 - ICI', True),
    ('ICI: Money market fund assets fell by $1.1 billion for week ending Mar 5', True),
    ('Acme money market funds rose by $13.45b for week ended Dec. 23rd - ICI|FJ', False),
    ('Acme shares fall as ' + _ICI, False),
    ('Money market funds may rise by $5 billion next week', False),
    ('Total money market fund assets rose by $5 billion at Example Capital for week ended March 5', False),
])
def test_weekly_money_market_series(title, expected):
    assert is_macro_story(dict(title=title)) is expected


@pytest.mark.parametrize('digest', [False, True])
@pytest.mark.parametrize('money_market', [False, True, 'regional_pmi'])
def test_release_uses_one_macro_send_and_keeps_original_key(isolated, dispatch, monkeypatch, digest, money_market):
    import scanner_engine
    from news_hourly_digest import queue_or_send

    for name, value in {
        'AI_TRADER_OPERATION_MODE': 'news_only', 'TELEGRAM_CHAT_ID': '-100123',
        'TELEGRAM_MACRO_NEWS_THREAD_ID': '212', 'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
        'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': str(money_market and digest), 'TELEGRAM_NEWS_NOT_BEFORE': '',
        'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': str(digest),
        'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': str(digest),
    }.items():
        monkeypatch.setenv(name, value)
    dispatch.post.return_value.json.return_value = {
        'ok': True, 'result': {'message_id': 905, 'chat': {'id': -100123}, 'message_thread_id': 212},
    }

    at = datetime.now(timezone.utc) - timedelta(seconds=2)
    stamp = at.isoformat().replace('+00:00', 'Z')
    original = _ICI if money_market else '🇨🇦 Canada: Core Retail Sales MoM +0.4%'
    shown = ('נכסי הקרנות הכספיות עלו ב־13.45 מיליארד דולר בשבוע שהסתיים ב־23 בדצמבר'
             if money_market else 'המכירות הקמעונאיות בקנדה עלו ב-0.4%')
    if money_market == 'regional_pmi':
        from news_quality import translate_public_news
        original = 'US CHICAGO PMI ACTUAL 53.9 (FORECAST 56, PREVIOUS 57.4) $MACRO|FJ'
        monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError))
        shown = translate_public_news(dict(id=1, title=original, scope='market', provider='telegram_channels',
                                           published_at=stamp), explain=True)['title_he']
        assert all(token in shown for token in ('PMI', '53.9', 'תחזית 56,', '57.4'))
    with isolated() as conn:
        cur = conn.cursor()
        cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,
            provider,content_hash,analysis_status) VALUES('fixture','market',?,'Synthetic','https://example.test/',
            ?,?,?,?,'public_translated')""", (original, stamp, stamp,
            'yahoo_priority' if digest and not money_market else 'telegram_channels', 'a' * 20))
        row = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?', (cur.lastrowid,)).fetchone())
        key = f"market-news:{row['id']}:{row['content_hash']}"
        assert queue_or_send(cur, row, key, 'market_news', shown, at, title=shown)
        assert not queue_or_send(cur, row, key, 'market_news', shown, at, title=shown)
        conn.commit()

    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_called_once()
    assert dispatch.post.call_args.kwargs['data']['message_thread_id'] == 212
    with isolated() as conn:
        source = conn.execute('SELECT event_type,status FROM scanner_telegram_outbox WHERE dedupe_key=?', (key,)).fetchone()
    assert source['event_type'] == 'market_news'
    assert source['status'] == ('news_digest_member' if digest and money_market != 'regional_pmi' else 'sent')
