"""Reconstructed English forecasts with isolated SQLite and mocked translation/Telegram."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from news_hourly_digest import _route
from news_macro_routing import is_macro_story, notice_is_macro
from news_quality import _clarify_mainland, public_headline_complete, source_facts
from telegram_presentation import telegram_text
from test_earnings_news_routing import dispatch
from test_news_au_unemployment import ingest, setup_news
from test_sec_public_editorial import isolated


GDP = ('Norges Bank Sees 2026 Mainland GDP Growth At 1.1% Vs 0.9% In Sept\n'
       '- Sees 2027 Mainland GDP Growth At 1.0% Vs 1.0% In Sept\n'
       '- Sees 2028 Mainland GDP Growth At 1.0% Vs 1.0% In Sept\n(@synthetic_wire)')
CPI = ('Norges Bank Sees 2026 CPI-ATE At 3% Vs 3% In Sept\n'
       '- Sees 2027 CPI-ATE At 2.9% Vs 2.7% In Sept\n'
       '- Sees 2028 CPI-ATE At 2.4% Vs 2.4% In Sept\n(@synthetic_wire)')
AMBIGUOUS = ('נורגס בנק צופה צמיחתה של התוצר המקומי הגולמי (GDP) של היבשת ב-1.1% בשנת 2026, לעומת 0.9% בספטמבר\n'
             '- צופה צמיחתה של התוצר המקומי הגולמי של היבשת ב-1% בשנת 2027, לעומת 1% בספטמבר\n'
             '- צופה צמיחתה של התוצר המקומי הגולמי של היבשת ב-1% בשנת 2028, לעומת 1% בספטמבר')
CLEAR = ('נורגס בנק צופה צמיחה בתוצר של נורווגיה היבשתית (GDP) בשיעור של 1.1% בשנת 2026, לעומת 0.9% בספטמבר\n'
         '- צופה צמיחה בתוצר של נורווגיה היבשתית בשיעור של 1% בשנת 2027, לעומת 1% בספטמבר\n'
         '- צופה צמיחה בתוצר של נורווגיה היבשתית בשיעור של 1% בשנת 2028, לעומת 1% בספטמבר')
INFLATION = ('נורגס בנק צופה מדד CPI-ATE של 3% לשנת 2026 לעומת 3% בספטמבר\n'
             '- צופה מדד CPI-ATE של 2.9% לשנת 2027 לעומת 2.7% בספטמבר\n'
             '- צופה מדד CPI-ATE של 2.4% לשנת 2028 לעומת 2.4% בספטמבר')


def _source(wire):
    return dict(title=wire.splitlines()[0], source_facts_json=json.dumps(dict(source_excerpt=wire)),
                content_hash='a' * 20)


@pytest.mark.parametrize('wire', [
    GDP, CPI, '❗ BREAKING: 🇳🇴 ' + GDP.upper(),
    'Norges Bank sees CPI-ATE in 2026 at 3% - Sees 2027 CPI-ATE at 2.9%',
    'Norges Bank: Sees Mainland GDP Growth Of 1.1% In 2026 Vs. 0.9% In September.',
    'Norges Bank sees CPI-ATE for 2030 at 2.3% (Sept: 2.4%)|FJ',
    'NORGES BANK SEES 2031 MAINLAND GDP GROWTH −0.2% VS. JUNE 0.3%',
    'Norges Bank projects CPI‑ATE inflation of 2.9% for 2027 (vs 2.7% in Sep)',
])
def test_norges_forecast_uses_retained_annual_subject(monkeypatch, wire):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    row = _source(wire)
    assert _route(row, 'market_news', 'עדכון') == _route(row, 'stock_news', 'עדכון') == 'macro_news'
    assert _route(row, 'watchlist_news', 'עדכון') == 'watchlist_news'
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = row
    assert notice_is_macro(conn, dict(event_type='market_news', dedupe_key='market-news:9:' + 'a' * 20))
    assert not notice_is_macro(conn, dict(event_type='market_news', dedupe_key='market-news:9:' + 'b' * 20))
    monkeypatch.delenv('TELEGRAM_MACRO_NEWS_THREAD_ID')
    assert _route(row, 'market_news', 'עדכון') == 'market_news'


@pytest.mark.parametrize('wire', [
    GDP.replace('Norges Bank', 'Norges Bank Investment Management'),
    'Stocks gain after ' + GDP,
    'Correction: ' + CPI,
    'Norges Bank buys a 1.1% stake in Mainland GDP Growth Holdings',
    'Norges Bank sees 2026 CPI-ATE shares up 3%',
    'Norges Bank sees 2026 mainland GDP growth at 1.1% if oil prices fall',
    'Norges Bank sees 2026 mainland GDP growth at 1.1% in 2027',
    'Norges Bank may forecast CPI-ATE at 3% for 2026',
    'Norges Bank sees CPI-ATE at 3%',
    'Norges Bank sees 2026 CPI-ATE at 3',
    'Norges Bank sees 2026 headline CPI at 3%',
    'Norges Bank sees 2026 mainland China GDP growth at 1.1%',
    GDP.replace('0.9%', '0.9M'),
    GDP.replace('At 1.1%', 'At 1.1'),
    GDP.replace('2028', '2027'),
    CPI.replace('2028 CPI-ATE', '2028 Mainland GDP Growth'),
    GDP + '\n- Shares rally after the forecast',
    CPI + '\nRevision: 2.1%',
    GDP + ' ' * 2000,
])
def test_norges_does_not_route_issuer_preview_or_mixed_text(wire):
    assert not is_macro_story(_source(wire))


@pytest.mark.parametrize('wire,shown', [
    (CPI, AMBIGUOUS),
    (GDP + '\n- Other economies', AMBIGUOUS),
    (GDP.replace('1.1%', '-1.1%'), AMBIGUOUS),
    (GDP, AMBIGUOUS.replace('נורגס בנק', 'בנק אחר')),
    (GDP, CLEAR),
])
def test_only_the_matching_positive_mainland_phrase_changes(wire, shown):
    title, detail = shown.split('\n', 1)
    draft = dict(title_he=title, summary_he=detail)
    _clarify_mainland(source_facts(_source(wire)), draft)
    assert draft == dict(title_he=title, summary_he=detail)


@pytest.mark.parametrize('minus', ['-', '−'])
def test_norges_preserves_signed_forecasts_and_rejects_missing_values(minus):
    original = f'Norges Bank sees mainland GDP growth of {minus}0.2% in 2030 vs 0.1% in June'
    assert public_headline_complete(original, 'נורגס בנק צופה צמיחה של -0.2% בשנת 2030')
    assert not public_headline_complete(original, 'נורגס בנק צופה צמיחה של 0.2% בשנת 2030')
    assert not public_headline_complete(GDP.splitlines()[0], 'נורגס בנק צפה בספטמבר צמיחה של 0.9%')


@pytest.mark.parametrize('gate', [True, False])
@pytest.mark.parametrize('reverse', [False, True])
def test_norges_forecasts_stay_two_separate_macro_deliveries(isolated, dispatch, monkeypatch, gate, reverse):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', str(gate).lower())
    at = datetime.now(timezone.utc) - timedelta(seconds=20)
    wires = [(GDP, AMBIGUOUS, CLEAR), (CPI, INFLATION, INFLATION)]
    if reverse:
        wires.reverse()

    def model(*args, **kwargs):
        if 'duplicate_of' in kwargs['schema']['properties']:
            return dict(duplicate_of=0, material_new_fact=True)
        return dict(title_he=title, summary_he=detail)

    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    for index, (source, translation, expected) in enumerate(wires):
        title, detail = translation.split('\n', 1)
        assert ingest(source, 901 + index, at + timedelta(seconds=5 * index)) == 1
        assert scanner_engine.process_telegram_outbox()['sent'] == 1
        data = dispatch.post.call_args.kwargs['data']
        assert data['message_thread_id'] == 212
        assert data['text'] == telegram_text('📰 ' + expected.replace('\n', '\n\n', 1))
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    assert dispatch.post.call_count == 2
    with isolated() as conn:
        assert conn.execute('SELECT COUNT(*) FROM scanner_news').fetchone()[0] == 2
        for table in ('scanner_signals', 'scanner_orders', 'scanner_trades'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0
