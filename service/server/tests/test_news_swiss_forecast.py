"""Public flash and reconstructed follow-up. SQLite, stubbed translation and Telegram."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
import requests

from test_earnings_news_routing import dispatch
from news_macro_release_groups import COLLECT_FOR
from news_swiss_forecast import _forecast
from telegram_presentation import telegram_text
from test_news_au_unemployment import due, ingest, setup_news
from test_sec_public_editorial import isolated


FLASH = 'Swiss Government sees 2026 GDP (sport event adj) growth at 1.7% (previous forecast was 1.7%).|FJ'
FULL = ('Swiss Government: Sees 2026 GDP (Sport Event Adj) Growth At 1.7% (Prev Forecast: 1.7%)\n'
        '- Sees 2027 GDP (Sport Event Adj) Growth At 1.7% (Prev Forecast: 1.6%)\n'
        '- Sees 2028 GDP (Sport Event Adj) Growth At 1.7%\n'
        '- Sees 2026 CPI At 0.7% (Prev Forecast: 0.6%)\n'
        '- Sees 2027 CPI At 0.8% (Prev Forecast: 0.6%)\n'
        '- Sees 2028 CPI At 0.5%\n'
        '- Broader growth and setbacks from the Iran conflict or US trade policy are equally plausible\n'
        '(@synthetic_wire)')
HEAD = 'ממשלת שווייץ צופה צמיחת תוצר מקומי גולמי (מתואם לאירועי ספורט) של 1.7% בשנת 2026'
SHORT = HEAD + ' (התחזית הקודמת הייתה 1.7%).'
LONG = HEAD.replace('שווייץ', 'שווייץ:') + ' (תחזית קודמת: 1.7%)'
DETAIL = ('• צמיחת התוצר בניכוי אירועי ספורט ב־2027: 1.7% (תחזית קודמת: 1.6%) וב־2028: 1.7%\n'
          '• מדד המחירים לצרכן ב־2026: 0.7% (קודם 0.6%), ב־2027: 0.8% (קודם 0.6%) וב־2028: 0.5%\n'
          '• הסיכוי לצמיחה רחבה יותר דומה לסיכון לנסיגה עקב הסכסוך עם איראן או מדיניות הסחר של ארה״ב.')
RICH_POST = '📰 ' + LONG + '\n\n' + DETAIL


def _ingest(monkeypatch, wire, title, detail, number, at):
    import scanner_engine

    def model(*args, **kwargs):
        if 'duplicate_of' in kwargs['schema']['properties']:
            return dict(duplicate_of=0, material_new_fact=True)
        return dict(title_he=title, summary_he=detail)

    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    return ingest(wire, number, at)


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('gate', [True, False])
def test_only_full_outlook_delivered_in_either_order(isolated, dispatch, monkeypatch, reverse, gate):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', str(gate).lower())
    at = datetime.now(timezone.utc) - timedelta(seconds=40)
    wires = [(FLASH, SHORT, ''), (FULL, LONG, DETAIL)]
    if reverse:
        wires.reverse()
    assert _ingest(monkeypatch, *wires[0], 501, at) == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    _ingest(monkeypatch, *wires[1], 502, at + timedelta(seconds=31))
    with isolated() as conn:
        assert conn.execute('SELECT COUNT(*) FROM scanner_news').fetchone()[0] == 2
        outbox = conn.execute("""SELECT o.status,o.message,n.title FROM scanner_news n
            JOIN scanner_telegram_outbox o
              ON o.dedupe_key='market-news:' || CAST(n.id AS TEXT) || ':' || n.content_hash
            ORDER BY o.status""").fetchall()
        assert len(outbox) == 2
        assert outbox[0]['status'] == 'cancelled' and outbox[0]['title'] == FLASH
        assert outbox[1]['status'] == 'pending' and outbox[1]['title'] == FULL.splitlines()[0]
        assert outbox[1]['message'] == RICH_POST
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212 and data['text'] == telegram_text(RICH_POST)
    with isolated() as conn:
        for table in ('scanner_signals', 'scanner_orders', 'scanner_trades'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0


@pytest.mark.parametrize('wire,copy,delay', [
    (FLASH.replace('1.7%', '1.71%', 1), SHORT.replace('1.7%', '1.71%', 1), 31),
    (FLASH.replace('was 1.7%', 'was 1.6%'), SHORT.replace('הייתה 1.7%', 'הייתה 1.6%'), 31),
    (FLASH.replace('2026', '2025'), SHORT.replace('2026', '2025'), 31),
    (FLASH, SHORT, int(COLLECT_FOR.total_seconds()) + 1),
    (FLASH + '\n- Oil prices pose downside risks', SHORT, 31),
])
def test_different_prints_or_extra_risks_stay_separate(isolated, dispatch, monkeypatch, wire, copy, delay):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=delay + 5)
    extra = 'מחירי הנפט מהווים סיכון לצמיחה.' if '\n' in wire else ''
    assert _ingest(monkeypatch, wire, copy, extra, 503, at) == 1
    assert _ingest(monkeypatch, FULL, LONG, DETAIL, 504, at + timedelta(seconds=delay)) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 2
    if extra:
        assert extra in dispatch.post.call_args_list[0].kwargs['data']['text']


@pytest.mark.parametrize('source,shown', [
    ('Correction: ' + FLASH, SHORT),
    (FULL + '\nCorrection: earlier estimate withdrawn', RICH_POST),
    (FLASH.replace('Government', 'National Bank'), SHORT),
    (FLASH.replace('Swiss Government', 'OECD'), SHORT),
    (FLASH.replace('sport event adj', 'not sport event adj'), SHORT),
    (FLASH.replace('GDP', 'nominal GDP'), SHORT),
    (FLASH.replace('1.7%', '1.7'), SHORT),
    (FLASH.replace('1.7%', '-1.7%'), SHORT),
    (FLASH.replace('previous forecast', 'market forecast'), SHORT),
    (FLASH + '\n- Risks remain balanced', SHORT),
    (FULL.replace('2027 GDP', '2029 GDP'), RICH_POST),
    (FULL, RICH_POST.replace('0.8%', '0.9%')),
    (FULL, RICH_POST.replace('1.7%', '1.6%', 1)),
    (FULL, RICH_POST.replace('ספורט', 'מכסים')),
    (FULL, RICH_POST.replace('מתואם', 'לא מתואם')),
    (FLASH, SHORT + '\nסיכון נוסף לצמיחה.'),
    (FULL, LONG),
])
def test_requires_evidence_for_the_same_forecast(source, shown):
    row = dict(title=source.splitlines()[0], source_facts_json=json.dumps(dict(source_excerpt=source)))
    assert _forecast(row, shown) is None


def test_lone_flash_retries_without_being_rewritten(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=40)
    assert _ingest(monkeypatch, FLASH, SHORT, '', 505, at) == 1
    dispatch.post.side_effect = [requests.ConnectTimeout(), dispatch.post.return_value,
                                 dispatch.post.return_value]
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['failed'] == 1
    assert _ingest(monkeypatch, FULL, LONG, DETAIL, 506, at + timedelta(seconds=31)) == 1
    due(isolated, 'retry')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert [call.kwargs['data']['text'] for call in dispatch.post.call_args_list] == [
        telegram_text('📰 ' + SHORT), telegram_text('📰 ' + SHORT), telegram_text(RICH_POST)]


def test_held_outlook_cannot_silence_the_flash(isolated, dispatch, monkeypatch):
    import news_publication_gate
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=40)
    assert _ingest(monkeypatch, FLASH, SHORT, '', 507, at) == 1
    held = news_publication_gate.Decision('hold', 'market_news', 'fixture_hold')
    monkeypatch.setattr(news_publication_gate, 'decide', Mock(return_value=held))
    assert _ingest(monkeypatch, FULL, LONG, DETAIL, 508, at + timedelta(seconds=31)) == 0
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert dispatch.post.call_args.kwargs['data']['text'] == telegram_text('📰 ' + SHORT)


def test_forecast_matching_is_not_tied_to_incident_year_or_numbers():
    wire = FLASH.replace('2026', '2031').replace('1.7%', '-0.2%', 1)
    shown = SHORT.replace('2026', '2031').replace('1.7%', '-0.2%', 1)
    row = dict(title=wire, source_facts_json=json.dumps(dict(source_excerpt=wire)))
    forecast = _forecast(row, shown)
    assert forecast.lead == ('2031', '-0.2%', '1.7%') and not forecast.detailed


@pytest.mark.parametrize('state', ['claimed', 'attempted', 'superseded', 'sent'])
def test_non_pending_or_stale_flash_cannot_be_replaced(isolated, dispatch, monkeypatch, state):
    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=40)
    assert _ingest(monkeypatch, FLASH, SHORT, '', 509, at) == 1
    with isolated() as conn:
        if state == 'superseded':
            conn.execute("UPDATE scanner_news SET content_hash='newer-version'")
        elif state == 'attempted':
            conn.execute("UPDATE scanner_telegram_outbox SET attempts=1")
        else:
            conn.execute("UPDATE scanner_telegram_outbox SET status=?", ('sent' if state == 'sent' else 'sending',))
        before = dict(conn.execute('SELECT * FROM scanner_telegram_outbox').fetchone())
    assert _ingest(monkeypatch, FULL, LONG, DETAIL, 510, at + timedelta(seconds=31)) == 1
    with isolated() as conn:
        rows = conn.execute('SELECT * FROM scanner_telegram_outbox ORDER BY id').fetchall()
        assert len(rows) == 2 and dict(rows[0]) == before
        assert rows[1]['status'] == 'pending' and rows[1]['message'] == RICH_POST


def test_another_detailed_outlook_is_not_a_flash(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=40)
    earlier = FULL.replace('Prev Forecast: 1.7%', 'Previous Forecast Was 1.7%').split('- Broader')[0].strip()
    assert _ingest(monkeypatch, earlier, LONG, DETAIL.rsplit('\n', 1)[0], 511, at) == 1
    assert _ingest(monkeypatch, FULL, LONG, DETAIL, 512, at + timedelta(seconds=31)) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 2
    assert dispatch.post.call_args.kwargs['data']['text'] == telegram_text(RICH_POST)
