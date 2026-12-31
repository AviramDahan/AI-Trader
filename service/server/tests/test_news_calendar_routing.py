"""Synthetic wire headlines and a mocked Telegram transport, never live news."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from news_hourly_digest import _route, queue_or_send
from news_macro_routing import notice_is_macro
from test_earnings_news_routing import dispatch
from test_sec_public_editorial import isolated


PH_RATE = 'Philippines hikes interest rates even as economy keeps slowing'


@pytest.mark.parametrize('title', [
    'Australia Manufacturing Flash PMI 51.1 (prev 50.1)',
    'Judo Bank Australia Services PMI Dec P: 52.0 (prev 51.2)',
    'Japan Composite Flash PMI: 51.3',
    '🇯🇵 Japan: au Jibun Bank Japan Manufacturing PMI Dec: 52.1',
    '‼ BREAKING: FRENCH MANUFACTURING PMI FLASH ACTUAL 48.7 (FORECAST 49.9, PREVIOUS 50.2) $MACRO|FJ',
    'France HCOB Services PMI Flash Actual 50.2 (Forecast 50.1, Previous 51.2)',
    'HCOB Germany Composite PMI Dec P: 51.3 (prev 51.1)',
    'German Flash Manufacturing PMI: 50.3',
    'Eurozone Services PMI Flash Actual 51.1',
    'S&P Global Euro Area Flash Composite PMI: 49.8',
    # Synthetic US flash PMI variants, not captured source payloads.
    'S&P Global US Services PMI (Flash): 51.1',
    '🇺🇸 US: S&P Global Composite PMI Flash Actual 50.3',
    'S&P Global U.S. Manufacturing PMI (Flash) 49.8',
    '❗ US S&P SERVICES PMI FLASH ACTUAL 51.1 (FORECAST 50.9, PREVIOUS 51.2) $MACRO|FJ',
    'S&P US Composite PMI (Flash): 50.3 (est. 50.1; prev 51.2)',
    'U.S. S&P Flash Manufacturing PMI: 49.8',
    'S&P Global Services PMI US Flash Actual 51.1 (Forecast 50.9, Previous 51.2)',
    'S&P Global Composite PMI U.S. (Flash): 50.3',
    'S&P Manufacturing PMI (Flash) US: 49.8 (prior 49.1)',
    'S&P United States Manufacturing Flash PMI Actual 49.8',
    'UK Services CPI YoY Actual 4.0% (Forecast 4.1%, Previous 4.3%)',
    "U.K.'s Nov. Services CPI (Y/Y): 4.1%",
    'Italy HICP Final YoY Actual 1.2%',
    'S. Korea Unemployment Rate SA Nov: 3.0%',
    '🇰🇷 South Korea: Seasonally Adjusted Unemployment Rate 2.9%',
    'KOREAN UNEMPLOYMENT RATE ACTUAL 3.1% (FORECAST 3.2%, PREVIOUS 3.0%)',
    'DUTCH UNEMPLOYMENT RATE SA ACTUAL 4.2% (FORECAST -, PREVIOUS 4.0%) $MACRO|FJ',
    'Dutch November unemployment rate at 4.2%: CBS|FJ',
    'Japan Total Trade Balance Nov: -120.5B (est 50.3B; prev 48.1B)',
    'ITALIAN INTERNATIONAL TRADE BALANCE ACTUAL 0.913B (PREVIOUS 2.083B)',
    '🇮🇹 Italy: International Trade Balance (Oct): €0.913B (prev 2.083B)',
    "Italy's Oct. International Trade Balance: 0.913B",
    # Reconstructed monthly survey wires, not captured Telegram payloads.
    'Australia Consumer Inflation Expectations Dec: 4.8% (prev 5.3%)',
    "Australia's Dec. Consumer Inflation Expectations: 4.8% (prior 5.3%)",
    '🇦🇺 Australia: Consumer Inflation Expectations (December 2026): 4.8% (est 5.2%; prev 5.3%)',
    '❗ AUSTRALIAN CONSUMER INFLATION EXPECTATIONS (JAN) ACTUAL 5.1% (FORECAST -, PREVIOUS 4.8%) $MACRO|FJ',
    # Synthetic releases. The plain GDP series already matched before this change.
    'New Zealand GDP QoQ Actual 0.4% (Forecast 0.3%, Previous 0.2%)',
    'New Zealand GDP Expenditure QoQ Actual 0.6% (Forecast -, Previous 0.4%)',
    '❗ NEW ZEALAND EXPENDITURE GDP QOQ ACTUAL 0.6% (FORECAST -, PREVIOUS 0.4%) $MACRO|FJ',
    'New Zealand Expenditure GDP QoQ Actual 0.6% (Forecast -, Previous 0.4%)',
    '🇳🇿 New Zealand: Expenditure-based GDP (Q/Q): −0.2% (est. +0.1%; prev 0.4%)',
    'NZ Expenditure GDP Q/Q Actual: +0.5%',
    'NZ GDP Expenditure (QoQ): 0.6% (prior 0.4%)',
    # Reconstructed MBA wires, not captured source payloads.
    'US MBA MORTGAGE APPLICATIONS ACTUAL -0.9% (FORECAST -, PREVIOUS 0.5%)',
    '❗ U.S. MBA 30-YR MORTGAGE RATE ACTUAL 7.32% (FORECAST -, PREVIOUS 7.35%) $MACRO|FJ',
    '🇺🇸 US: MBA Mortgage Applications (WoW): −0.9%',
    'US MBA 30-Year Mortgage Rate 7.32% (prior 7.35%)',
    'MBA Mortgage Applications -0.9%',
    'MBA 30 Year Fixed Mortgage Rate: 7.32% prev 7.35%',
    # Synthetic EIA releases. Routing does not assert publication eligibility.
    'EIA GASOLINE INVENTORIES ACTUAL 1.138M (FORECAST 2M, PREVIOUS 1.733M) $MACRO|FJ',
    '❗ EIA GASOLINE INVENTORIES ACTUAL 3.109M (FORECAST 2.8M, PREVIOUS 4.415M) $MACRO|FJ',
    'EIA CRUDE OIL INVENTORIES ACTUAL -2.074M (FORECAST 2.17M, PREVIOUS 2.361M)',
    'EIA DISTILLATE INVENTORIES ACTUAL 0.637M (FORECAST 1.8M, PREVIOUS 5.894M)',
    'EIA CRUDE CUSHING INVENTORIES ACTUAL -0.257M (FORECAST -, PREVIOUS -0.530M)',
    '🇺🇸 US: EIA Crude Inventories Actual: −2.074M',
    'U.S. EIA Weekly Distillate Stocks: +0.637 million barrels (est. 1.8M; prev 5.894M)',
    'EIA Cushing Crude Oil Stocks: -0.257M (prior -0.530M)',
    PH_RATE,
    '🇵🇭 The Philippines raises interest rates despite a prolonged economic slowdown',
    'Philippine central bank raises key interest rate by 25 basis points',
    'Philippine Central Bank Raises Rates for Fifth Straight Meeting',
    '❗ BREAKING: Philippine central bank cut its benchmark rate by 50 bps',
    'Indonesia hikes rates as rupiah drops',
    'Indonesia hikes rates in a surprise move as rupiah weakens',
    'Bank Indonesia unexpectedly raises its benchmark interest rate by 25 bps',
    'INDONESIAN INTEREST RATE DECISION ACTUAL 5% (FORECAST 5%, PREVIOUS 4.75%)',
])
def test_calendar_uses_retained_subject_and_preserves_specialized_routes(monkeypatch, title):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    row = dict(title=title, content_hash='a' * 20)
    assert _route(row, 'market_news', 'עדכון') == 'macro_news'
    assert _route(row, 'stock_news', 'עדכון') == 'macro_news'
    assert _route(row, 'watchlist_news', 'עדכון') == 'watchlist_news'
    assert _route(row, 'position_news', 'עדכון') == 'watchlist_news'
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = row
    assert notice_is_macro(conn, dict(event_type='market_news', dedupe_key='market-news:9:' + 'a' * 20))
    assert not notice_is_macro(conn, dict(event_type='market_news', dedupe_key='market-news:9:' + 'b' * 20))
    monkeypatch.delenv('TELEGRAM_MACRO_NEWS_THREAD_ID')
    assert _route(row, 'market_news', 'עדכון') == 'market_news'


@pytest.mark.parametrize('title', [
    'S&P Global shares rise after German Flash Manufacturing PMI',
    'Acme shares gain after US S&P Services PMI Flash Actual 51.1',
    'S&P Global Services PMI US Flash Holdings reports record sales',
    'US S&P Services PMI Flash Preview: 51.1 expected',
    'S&P Global Composite PMI US (Flash) Forecast 50.3 (Previous 51.2)',
    'Commentary: S&P US Manufacturing PMI (Flash) 49.8',
    'US S&P Services PMI Flash 51.1 could mean higher rates',
    'S&P Composite PMI (Flash) US actual 50.3%',
    'S&P US Services PMI Flash Actual 151.1',
    'US S&P Manufacturing PMI Flash Actual 49.8 (Forecast 51.5, Previous 101)',
    'S&P US Services PMI Flash',
    'S&P Composite PMI Flash Actual 50.3',
    'Canada S&P Manufacturing PMI Flash Actual 49.8',
    'French Manufacturing PMI Corporation reports earnings',
    'Japan Composite PMI Ltd announces a merger',
    'Australia Services PMI Holdings posts record profit',
    'UK Services CPI Inc. raises its outlook',
    'South Korea Telecom cuts rates as competition increases',
    'Japan Total Trade Balance LLC announces a merger',
    'International Trade Balance Actual 0.913B (previous 2.083B)',
    'Italy International Trade Balance',
    'Italy International Trade Balance Holdings reports results',
    'Italy International Trade Balance (ITB) shares gain 5%',
    'Italian shares rise after Italy International Trade Balance Actual 0.913B',
    'Australia consumer inflation expectations ease in December',
    'A poll puts Australia Consumer Inflation Expectations Dec: 4.8% (prev 5.3%)',
    'Australia Consumer Inflation Expectations Holdings gains 4.8%',
    'Australia Consumer Inflation Expectations Dec Forecast 4.8% (prev 5.3%)',
    'Australia Consumer Inflation Expectations Dec: 4.8% expected',
    'Australia Consumer Inflation Expectations Dec: 4.8% (prev 5.3%) could lift AUD',
    'Australia Consumer Inflation Expectations Dec: 4.8 (prev 5.3%)',
    'Australia Consumer Inflation Expectations Dec: 4.8% (prev 5.3M)',
    'Australia Consumer Inflation Expectations Dec: 4.8% (est 5.2; prev 5.3%)',
    'Australia Consumer Inflation Expectations Dec: (prev 5.3%)',
    'Australia Consumer Inflation Expectations: 4.8%',
    'Australia Consumer Inflation Expectations Q4: 4.8% (prev 5.3%)',
    'Canada Consumer Inflation Expectations Dec: 4.8% (prev 5.3%)',
    'Consumer Inflation Expectations Dec: 4.8% (prev 5.3%)',
    'Acme shares jump after New Zealand Expenditure GDP QoQ Actual 0.6%',
    'New Zealand Expenditure GDP Holdings reports 0.6% growth',
    'New Zealand Expenditure GDP QoQ Forecast 0.6% (Previous 0.4%)',
    'New Zealand Expenditure GDP QoQ Actual 0.6% could lift NZD',
    'NZ GDP Expenditure QoQ: 0.6% expected',
    'New Zealand Expenditure GDP QoQ Actual 0.6% (Forecast -, Previous 0.4M)',
    'New Zealand Expenditure GDP QoQ Actual 0.6',
    'New Zealand Expenditure GDP QoQ',
    'Expenditure GDP QoQ Actual 0.6%',
    'Australia Expenditure GDP QoQ Actual 0.6%',
    'US MBA Mortgage Applications',
    'US MBA Mortgage Applications forecast -0.9%',
    'US MBA Mortgage Applications Holdings gains 5%',
    'US MBA Mortgage Applications actual -0.9% (forecast -, previous 6.1M)',
    'US 30-Year Mortgage Rate 7.32%',
    'US MBA 30-Year Mortgage Rate could reach 7.32%',
    'Lender gains after US MBA Mortgage Applications -0.9%',
    'API CRUDE OIL INVENTORIES ACTUAL -2.074M (FORECAST -, PREVIOUS 2.361M)',
    'EIA GASOLINE INVENTORIES FORECAST 3.109M (PREVIOUS 4.415M)',
    'EIA Distillate Stocks: 0.637M expected',
    'EIA Crude Inventories Actual -2.074M could lift oil prices',
    'EIA Cushing Crude Stocks Actual -0.257M (Forecast -, Previous -)',
    'EIA Gasoline Inventories Actual 3.109M (Forecast 2.8%, Previous 4.415M)',
    'EIA Crude Oil Inventories Actual 2.074%',
    'EIA Distillate Inventories Actual 0.637',
    'EIA Crude Inventories Holdings reports 2.074M in sales',
    'Acme shares gain after EIA Gasoline Inventories Actual 3.109M',
    'Oil rises on EIA Crude Oil Inventories Actual -2.074M',
    'US Gasoline Inventories Actual 3.109M',
    '#OOTT | US Crude Oil Inventories: -2.074M; Distillates: +637K; Cushing: -257K',
    'EIA CRUDE OIL INVENTORIES ACTUAL -2.074M #OOTT',
    'Philippines may hike interest rates even as economy keeps slowing',
    'Philippines hikes power rates even as economy keeps slowing',
    'Philippines hikes rates on imports despite a prolonged economic slowdown',
    'Philippines raises corporate tax rates by 25 basis points',
    'Philippine National Bank raises key interest rate by 25 basis points',
    'Bank of the Philippine Islands raises interest rates even as economy keeps slowing',
    'Philippine central bank raises interest rates on consumer loans',
    'Philippine central bank raises key interest rate by 25 basis points next month',
    'Philippines approves bank merger',
    'Bank shares gain after ' + PH_RATE,
    PH_RATE + '?',
    PH_RATE + ' according to a forecast',
    'Bank of America hikes rates as the dollar strengthens',
    'Indonesia hikes rates on imported cars',
    'Indonesia raises corporate tax rates by 1%',
    'Indonesia Holdings cuts its policy rate to 5%',
    'Indonesia ETF gains after the central bank hikes rates',
])
def test_issuer_or_translation_only_mention_keeps_general_destination(monkeypatch, title):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    assert _route(dict(title=title), 'market_news', 'UK Services CPI YoY 4%') == 'market_news'


def test_philippine_rate_routing_does_not_grant_publication_or_use_the_translation(monkeypatch):
    from news_publication_gate import decide

    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    row = dict(provider='telegram_channels', source_kind='telegram_post', scope='market',
               source_facts_json=json.dumps({'title': PH_RATE, 'source_excerpt': PH_RATE}))
    assert decide(row, 'market_news').disposition == 'review'
    assert _route(row, 'market_news', 'עדכון') == 'macro_news'
    issuer = dict(row, title='Philippine bank shares climb after central bank decision')
    assert _route(issuer, 'market_news', PH_RATE) == 'market_news'


@pytest.mark.parametrize('tail,expected', [
    ('', 'macro_news'),
    ('\n(@synthetic_wire)', 'macro_news'),
    ('\n(FORECAST -, PREVIOUS 2.361M) $MACRO|FJ', 'macro_news'),
    ('\n#OOTT | Distillates: +637K; Cushing: -257K', 'market_news'),
    ('\nAPI estimates a 2M draw', 'market_news'),
    ('\nWTI rallied as investors reacted', 'market_news'),
    ('\nOutput is forecast to rise next week', 'market_news'),
    ('\nAcme announces a new refinery deal', 'market_news'),
    ('\nEIA GASOLINE INVENTORIES ACTUAL 3.109M', 'market_news'),
])
def test_eia_requires_a_standalone_retained_wire(monkeypatch, tail, expected):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    title = '❗ EIA CRUDE OIL INVENTORIES ACTUAL -2.074M'
    row = dict(title=title, content_hash='a' * 20, source_facts_json=json.dumps({'source_excerpt': title + tail}))
    assert _route(row, 'market_news', 'עדכון') == expected
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = row
    notice = dict(event_type='market_news', dedupe_key='market-news:9:' + row['content_hash'])
    assert notice_is_macro(conn, notice) == (expected == 'macro_news')


@pytest.mark.parametrize('tail,expected', [
    ('\n(FORECAST -, PREVIOUS 0.4%) $MACRO|FJ\n(@synthetic_wire)', 'macro_news'),
    ('\nInvestors expect the NZ dollar to rise', 'market_news'),
    ('\nAcme reports a 2% profit increase', 'market_news'),
])
def test_nz_gdp_uses_the_retained_release_not_the_translation(monkeypatch, tail, expected):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    title = 'New Zealand Expenditure GDP QoQ Actual 0.6%'
    shown = 'התמ״ג של ניו זילנד לפי הוצאות עלה ב-0.6% לעומת הרבעון הקודם'
    facts = json.dumps({'title': title, 'source_excerpt': title + tail})
    assert _route(dict(source_facts_json=facts), 'market_news', shown) == expected
    assert _route(dict(title='Acme shares gained 0.6%'), 'market_news', shown) == 'market_news'


@pytest.mark.parametrize('tail,expected', [
    ('\n(prev 5.3%)\n(@synthetic_wire)', 'macro_news'),
    ('\nA weaker reading could lift Australian shares', 'market_news'),
    ('\nAustralia Unemployment Rate Nov: 4.9%', 'market_news'),
])
def test_australian_survey_requires_a_standalone_source(monkeypatch, tail, expected):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    title = 'Australia Consumer Inflation Expectations Dec: 4.8%'
    shown = 'ציפיות האינפלציה של הצרכנים באוסטרליה בדצמבר: 4.8% (בעבר 5.3%)'
    facts = json.dumps({'title': title, 'source_excerpt': title + tail})
    assert _route(dict(source_facts_json=facts), 'market_news', shown) == expected
    assert _route(dict(title='Acme shares rose 4.8%'), 'market_news', shown) == 'market_news'


@pytest.mark.parametrize('digest', [False, True], ids=['direct', 'single-post-digest'])
@pytest.mark.parametrize('original,shown,thread', [
    ('Japan Composite Flash PMI: 51.3', 'מדד מנהלי הרכש המשולב ביפן עמד על 51.3', 212),
    ('US S&P Services PMI Flash Actual 51.1', 'מדד מנהלי הרכש הראשוני בשירותים בארה״ב עמד על 51.1', 212),
    ('S&P Global Composite PMI US (Flash): 50.3', 'מדד מנהלי הרכש המשולב הראשוני בארה״ב עמד על 50.3', 212),
    ('S&P US Manufacturing PMI (Flash) 49.8', 'מדד מנהלי הרכש הראשוני בתעשייה בארה״ב עמד על 49.8', 212),
    ('DUTCH UNEMPLOYMENT RATE SA ACTUAL 4.2% (FORECAST -, PREVIOUS 4.0%) $MACRO|FJ',
     'שיעור האבטלה בהולנד בניכוי עונתיות: 4.2% (קודם 4.0%)', 212),
    ('Acme shares rise after Dutch unemployment rate figures',
     'מניית אקמי עלתה בעקבות פרסום נתוני האבטלה בהולנד', 123),
    ('Australia Consumer Inflation Expectations Dec: 4.8% (prev 5.3%)',
     'ציפיות האינפלציה של הצרכנים באוסטרליה בדצמבר: 4.8% (בעבר 5.3%)', 212),
    ('Acme shares rise after Australia Consumer Inflation Expectations Dec: 4.8%',
     'מניית אקמי עלתה לאחר פרסום ציפיות האינפלציה באוסטרליה', 123),
    ('NEW ZEALAND EXPENDITURE GDP QOQ ACTUAL 0.6% (FORECAST -, PREVIOUS 0.4%) $MACRO|FJ',
     'התמ״ג של ניו זילנד לפי הוצאות עלה ב-0.6% לעומת עלייה של 0.4% ברבעון הקודם', 212),
    ('Italy International Trade Balance Actual 0.913B (previous 2.083B)',
     'מאזן הסחר הבינלאומי של איטליה עמד על 0.913 מיליארד לעומת 2.083 מיליארד קודם לכן', 212),
    ('US MBA Mortgage Applications Actual -0.9%', 'בקשות המשכנתה בארה״ב ירדו ב-0.9%', 212),
    ('US MBA 30-YR MORTGAGE RATE ACTUAL 7.32% (FORECAST -, PREVIOUS 7.35%)',
     'ריבית המשכנתאות בארה״ב ל-30 שנה ירדה ל-7.32% לעומת 7.35% קודם לכן', 212),
    ('EIA GASOLINE INVENTORIES ACTUAL 3.109M (FORECAST 2.8M, PREVIOUS 4.415M) $MACRO|FJ',
     'מלאי הבנזין גדל ב-3.109 מיליון חביות', 212),
    ('EIA CRUDE OIL INVENTORIES ACTUAL -2.074M', 'מלאי הנפט הגולמי ירד ב-2.074 מיליון חביות', 212),
    ('EIA GASOLINE INVENTORIES ACTUAL -463K', 'השינוי במלאי הבנזין בארה״ב: ירידה של 463 אלף חביות', 212),
    ('EIA DISTILLATE FUEL INVENTORIES ACTUAL +4.383M', 'השינוי במלאי התזקיקים בארה״ב: עלייה של 4.383 מיליון חביות', 212),
    ('EIA COMMERCIAL CRUDE OIL INVENTORIES ACTUAL +5M', 'מלאי הנפט הגולמי המסחרי עלה ב־5 מיליון חביות', 212),
    ('EIA DISTILLATE INVENTORIES ACTUAL 0.637M', 'מלאי התזקיקים גדל ב-0.637 מיליון חביות', 212),
    ('EIA CRUDE CUSHING INVENTORIES ACTUAL -0.257M (FORECAST -, PREVIOUS -0.530M)',
     'מלאי הנפט בקושינג ירד ב-0.257 מיליון חביות', 212),
    ('#OOTT | US Crude Oil Inventories: -2.074M; Distillates: +637K',
     'סיכום השינויים במלאי הנפט והתזקיקים בארה״ב', 123),
    (PH_RATE, 'פיליפינים מעלה את שיעורי הריבית למרות האטה מתמשכת בכלכלה', 212),
    ('Philippine National Bank raises interest rates even as economy keeps slowing',
     'הבנק המסחרי בפיליפינים העלה את הריבית למרות ההאטה במשק', 123),
    ('Indonesia hikes rates as rupiah drops', 'אינדונזיה העלתה את הריבית עם ירידת הרופיה', 212),
    ('Acme shares jump after UK Services CPI', 'מניית אקמי עלתה לאחר פרסום הנתונים בבריטניה', 123),
])
def test_dispatch_posts_once_to_the_intended_topic(isolated, dispatch, monkeypatch, digest, original, shown, thread):
    import scanner_engine

    for name, value in {
        'AI_TRADER_OPERATION_MODE': 'news_only', 'TELEGRAM_CHAT_ID': '-100123',
        'TELEGRAM_MACRO_NEWS_THREAD_ID': '212', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '123',
        'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true', 'TELEGRAM_NEWS_NOT_BEFORE': '',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
        'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': 'false',
        'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': str(digest),
        'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': str(digest),
    }.items():
        monkeypatch.setenv(name, value)
    dispatch.post.return_value.json.return_value = {
        'ok': True, 'result': {'message_id': 905, 'chat': {'id': -100123}, 'message_thread_id': thread},
    }
    at = datetime.now(timezone.utc) - timedelta(seconds=2)
    stamp = at.isoformat().replace('+00:00', 'Z')
    with isolated() as conn:
        cur = conn.cursor()
        cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,
            provider,content_hash,analysis_status) VALUES('fixture','market',?,'Synthetic','https://example.test/',
            ?,?,?,?,'public_translated')""", (original, stamp, stamp,
            'yahoo_priority' if digest else 'telegram_channels', 'a' * 20))
        row = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?', (cur.lastrowid,)).fetchone())
        key = f"market-news:{row['id']}:{row['content_hash']}"
        assert queue_or_send(cur, row, key, 'market_news', shown, at, title=shown)
        assert not queue_or_send(cur, row, key, 'market_news', shown, at, title=shown)
        conn.commit()

    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_called_once()
    assert dispatch.post.call_args.kwargs['data']['message_thread_id'] == thread
    with isolated() as conn:
        source = conn.execute('SELECT event_type,status FROM scanner_telegram_outbox WHERE dedupe_key=?', (key,)).fetchone()
        for table in ('scanner_signals', 'scanner_orders', 'scanner_trades'):
            assert conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
    assert source['event_type'] == 'market_news'
    assert source['status'] == ('news_digest_member' if digest else 'sent')
