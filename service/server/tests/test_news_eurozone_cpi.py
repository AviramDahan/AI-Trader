"""Direct Eurozone CPI wires through the reader, isolated store and mocked Telegram."""
from datetime import datetime, timedelta, timezone
from itertools import permutations
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from news_analyst_routing import CONTROLS
from news_macro_release_groups import COLLECT_FOR, parse, public_release
from telegram_presentation import telegram_text
from test_earnings_news_routing import dispatch
from test_news_au_unemployment import due, ingest, setup_news
from test_sec_public_editorial import isolated


CORE = 'EUROZONE CORE CPI YOY FINAL ACTUAL 2.4% (FORECAST 2.4%, PREVIOUS 2.4%) $MACRO|FJ'
YEAR = '❗ EUROZONE CPI YOY FINAL ACTUAL 3.7% (FORECAST 3.7%, PREVIOUS 3.7%) $MACRO|FJ'
MONTH = '❗ EUROZONE CPI MOM FINAL ACTUAL -0.6% (FORECAST -0.6%, PREVIOUS 0.5%) $MACRO|FJ'
HEADING = '📰 מדד המחירים לצרכן בגוש האירו · סופי\n'
ANNUAL = 'המדד הכללי (שנתי): בפועל 3.7% · צפי 3.7% · קודם 3.7%'
MONTHLY = 'המדד הכללי (חודשי): בפועל -0.6% · צפי -0.6% · קודם 0.5%'
UNDERLYING = 'מדד הליבה (שנתי): בפועל 2.4% · צפי 2.4% · קודם 2.4%'
BULLETIN = HEADING + '\n'.join([ANNUAL, MONTHLY, UNDERLYING])


def _start():
    return datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=2)


def _outbox(isolated):
    with isolated() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM scanner_telegram_outbox ORDER BY id')]


@pytest.mark.parametrize('wires', list(permutations([CORE, YEAR, MONTH])))
@pytest.mark.parametrize('gate', [True, False])
def test_final_cpi_is_one_macro_delivery_in_any_order(isolated, dispatch, monkeypatch, wires, gate):
    import scanner_engine
    from news_pipeline import _z

    setup_news(monkeypatch, dispatch)
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', str(gate).lower())
    at = _start()
    for i, wire in enumerate(wires):
        assert ingest(wire, 601 + i, at + timedelta(seconds=[0, 17, 23][i])) == int(i == 0)
    rows = _outbox(isolated)
    assert [r['status'] for r in rows] == ['pending', 'cancelled', 'cancelled']
    assert rows[0]['next_attempt_at'] == _z(at + COLLECT_FOR)
    assert rows[0]['message'] == BULLETIN
    assert rows[1]['last_error'] == rows[2]['last_error'] == 'covered_by_eurozone_cpi:' + str(rows[0]['id'])
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212 and data['text'] == telegram_text(BULLETIN)
    with isolated() as conn:
        assert conn.execute('SELECT COUNT(*) FROM scanner_news').fetchone()[0] == 3
        for table in ('scanner_signals', 'scanner_orders', 'scanner_trades'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0


@pytest.mark.parametrize('other', [
    YEAR.replace('CPI', 'CPİ'), YEAR.replace('FINAL', 'FLASH'), YEAR.replace('FINAL ', ''), YEAR.replace('FINAL', 'NOV FINAL'),
    YEAR.replace('FINAL', 'REVISED'), YEAR.replace('EUROZONE', 'EU'), YEAR.replace('CPI', 'HICP'),
    YEAR.replace('CPI', 'WEIGHTED CPI'), YEAR.replace('CPI', 'SERVICES CPI'),
    CORE.replace('YOY', 'MOM'), CORE.replace('CORE', 'UNDERLYING'), 'Correction: ' + CORE,
    MONTH.replace('ACTUAL', 'ESTIMATE'), MONTH.replace('0.5%', '0.5'), MONTH.replace('0.5%', '0.5M'),
    MONTH.replace('PREVIOUS', 'FLASH'), MONTH.replace('PREVIOUS', 'PREVIOUS MONTH'),
    MONTH.replace('FORECAST -0.6%', 'FORECAST -'), 'Company shares react to ' + YEAR,
])
def test_only_explicit_final_relay_metrics(other):
    assert parse(other, other) is None


@pytest.mark.parametrize('extra', ['\n- Services: 3.1%', '\nRevision: -0.5%', '\nNovember 2026', '\nMarket reaction'])
def test_mixed_or_incomplete_source_not_summarized(extra):
    assert not parse(MONTH, MONTH + extra)
    assert not parse(MONTH, '')
    assert not parse(MONTH, MONTH.replace('0.5%', '-0.5%'))


def test_telegram_scope_and_admission_required(monkeypatch):
    import news_publication_gate

    row = dict(scope='market', provider='telegram_channels', publisher='Telegram @wire', source_kind='telegram_post')
    wire = MONTH.replace('❗', '❗️').replace('-0.6%', '−0.6%').replace('0.5%', '+0.5%')
    facts = dict(title=wire, source_excerpt=wire)
    row['title'] = wire
    release = public_release(row, facts)
    assert release.figures == {'ez_mom': ('-0.6%', '-0.6%', '+0.5%', '')}
    assert release.edition == 'סופי' and not release.year and not release.period
    for change in [dict(provider='yahoo_priority'), dict(provider='other'), dict(source_kind='rss'),
                   dict(scope='watchlist'), dict(publisher='')]:
        assert not public_release({**row, **change}, facts)
    for verdict in ['hold', 'review', 'digest']:
        monkeypatch.setattr(news_publication_gate, 'decide', Mock(return_value=Mock(disposition=verdict)))
        assert not public_release(row, facts)


@pytest.mark.parametrize('old,new,shown', [
    ('ACTUAL -0.6%', 'ACTUAL +0.6%', 'בפועל +0.6%'),
    ('FORECAST -0.6%', 'FORECAST 0.6%', 'צפי 0.6%'),
    ('PREVIOUS 0.5%', 'PREVIOUS −0.5%', 'קודם -0.5%'),
    ('PREVIOUS 0.5%', 'PREVIOUS -0.6%', 'קודם -0.6%'),
    ('ACTUAL -0.6%', 'ACTUAL -0.61%', 'בפועל -0.61%'),
])
def test_changed_values_reach_a_separate_notice(isolated, dispatch, monkeypatch, old, new, shown):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = _start()
    assert ingest(YEAR, 610, at) == 1
    assert ingest(MONTH, 611, at + timedelta(seconds=1)) == 0
    assert ingest(MONTH.replace(old, new), 612, at + timedelta(seconds=2)) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 2
    posts = [c.kwargs['data'] for c in dispatch.post.call_args_list]
    assert all(p['message_thread_id'] == 212 for p in posts)
    assert posts[0]['text'] == telegram_text(HEADING + ANNUAL + '\n' + MONTHLY)
    assert shown in CONTROLS.sub('', posts[1]['text'])


@pytest.mark.parametrize('state', ['stale', 'changed', 'claimed', 'sent', 'attempted', 'expired', 'late'])
def test_do_not_absorb_changed_or_committed_messages(isolated, dispatch, monkeypatch, state):
    setup_news(monkeypatch, dispatch)
    at = _start()
    assert ingest(CORE, 620, at) == 1
    with isolated() as conn:
        if state == 'stale':
            conn.execute("UPDATE scanner_news SET content_hash='other-version'")
        elif state == 'changed':
            conn.execute("UPDATE scanner_telegram_outbox SET message=message || ' extra'")
        elif state in {'claimed', 'sent'}:
            conn.execute('UPDATE scanner_telegram_outbox SET status=?', ('sending' if state == 'claimed' else state,))
        elif state == 'attempted':
            conn.execute('UPDATE scanner_telegram_outbox SET attempts=1')
        elif state == 'expired':
            conn.execute("UPDATE scanner_telegram_outbox SET next_attempt_at='2000-01-01T00:00:00Z'")
    saved = _outbox(isolated)[0]
    delay = COLLECT_FOR + timedelta(seconds=1) if state == 'late' else timedelta(seconds=10)
    assert ingest(YEAR, 621, at + delay) == 1
    first, second = _outbox(isolated)
    assert first == saved and second['status'] == 'pending' and second['message'] == HEADING + ANNUAL


def test_retry_replays_unchanged_and_late_measure_stays_separate(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    at = _start()
    assert ingest(YEAR, 630, at) == 1
    assert ingest(CORE, 631, at + timedelta(seconds=1)) == 0
    dispatch.post.side_effect = [requests.ConnectTimeout(), dispatch.post.return_value, dispatch.post.return_value]
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['failed'] == 1
    assert ingest(MONTH, 632, at + timedelta(seconds=4)) == 1
    due(isolated, 'retry')
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 2
    batch = telegram_text(HEADING + ANNUAL + '\n' + UNDERLYING)
    assert [c.kwargs['data']['text'] for c in dispatch.post.call_args_list] == [
        batch, batch, telegram_text(HEADING + MONTHLY)]


def test_other_relay_remains_independent(isolated, dispatch, monkeypatch):
    import news_pipeline
    from telegram_news_reader import message_item

    setup_news(monkeypatch, dispatch)
    at = _start()
    assert ingest(YEAR, 640, at) == 1
    msg = SimpleNamespace(id=641, date=at, message=MONTH)
    assert news_pipeline.ingest_items([message_item(msg, 'second_wire', at)], at)['inserted'] == 1
    assert news_pipeline.analyze_news_jobs(at=at)['alerts'] == 1
    assert [r['message'] for r in _outbox(isolated)] == [HEADING + ANNUAL, HEADING + MONTHLY]


def test_dated_recap_with_a_different_comparison_stays_intact(isolated, dispatch, monkeypatch):
    import scanner_engine

    # Reconstructed, not a claim that the third series is core CPI.
    recap = ('Eurozone CPI (Y/Y) Nov F: 3.7% (est 3.7%; prev 3.7%)\n'
             '- CPI (M/M): -0.6% (est -0.6%; prev -0.6%)\n'
             '- Weighted CPI (Y/Y): 2.4% (est 2.4%; prev 2.4%)')
    title = 'מדד המחירים לצרכן בגוש האירו בנובמבר (שנתי): 3.7% (צפי 3.7%, קודם 3.7%)'
    detail = ('- מדד חודשי: -0.6% (צפי -0.6%, קודם -0.6%)\n'
              '- מדד משוקלל שנתי: 2.4% (צפי 2.4%, קודם 2.4%)')

    def model(*args, **kwargs):
        if 'duplicate_of' in kwargs['schema']['properties']:
            return dict(duplicate_of=0, material_new_fact=True)
        return dict(title_he=title, summary_he=detail)

    setup_news(monkeypatch, dispatch)
    at = _start()
    for i, wire in enumerate([CORE, YEAR, MONTH]):
        ingest(wire, 650 + i, at + timedelta(seconds=i))
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    assert ingest(recap, 653, at + timedelta(seconds=35)) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 2
    assert [c.kwargs['data']['text'] for c in dispatch.post.call_args_list] == [
        telegram_text(BULLETIN), telegram_text('📰 ' + title + '\n\n' + detail)]


def test_sign_edit_on_the_same_post_remains_a_new_version(isolated, dispatch, monkeypatch):
    import news_pipeline
    import scanner_engine
    from telegram_news_reader import message_item

    setup_news(monkeypatch, dispatch)
    at = _start()
    assert ingest(MONTH, 701, at) == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    edited = SimpleNamespace(id=701, date=at, message=MONTH.replace('ACTUAL -0.6%', 'ACTUAL 0.6%'))
    item = message_item(edited, 'synthetic_wire', at)
    assert news_pipeline.ingest_items([item], at)['inserted'] == 0
    assert news_pipeline.analyze_news_jobs(at=at)['alerts'] == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert [c.kwargs['data']['text'] for c in dispatch.post.call_args_list] == [
        telegram_text(HEADING + MONTHLY), telegram_text(HEADING + MONTHLY.replace('בפועל -', 'בפועל '))]


def test_stale_covered_member_prevents_another_merge(isolated, dispatch, monkeypatch):
    setup_news(monkeypatch, dispatch)
    at = _start()
    assert ingest(CORE, 702, at) == 1
    assert ingest(YEAR, 703, at) == 0
    with isolated() as conn:
        conn.execute("UPDATE scanner_news SET content_hash='changed' WHERE title=?", (YEAR,))
    original = _outbox(isolated)
    assert ingest(MONTH, 704, at) == 1
    rows = _outbox(isolated)
    assert rows[:2] == original and rows[-1]['message'] == HEADING + MONTHLY


def test_blocked_enqueue_cannot_contribute_to_an_admitted_bulletin(isolated, dispatch, monkeypatch):
    import news_events.control

    setup_news(monkeypatch, dispatch)
    at = _start()
    assert ingest(CORE, 705, at) == 1
    original = _outbox(isolated)
    monkeypatch.setattr(news_events.control, 'publication_allowed', Mock(return_value=False))
    assert ingest(MONTH, 706, at) == 0
    assert _outbox(isolated) == original


def test_adjacent_days_are_different_releases(isolated, dispatch, monkeypatch):
    setup_news(monkeypatch, dispatch)
    at = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    assert ingest(MONTH, 707, at - timedelta(seconds=1)) == 1
    assert ingest(YEAR, 708, at) == 1
    assert [r['message'] for r in _outbox(isolated)] == [HEADING + MONTHLY, HEADING + ANNUAL]


@pytest.mark.parametrize('gate', [True, False])
@pytest.mark.parametrize('index', [0, 1, 2])
def test_edit_of_any_pending_member_keeps_other_measures_once(isolated, dispatch, monkeypatch, gate, index):
    import news_pipeline
    import scanner_engine
    from telegram_news_reader import message_item

    setup_news(monkeypatch, dispatch)
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', str(gate).lower())
    at = _start()
    originals = [CORE, YEAR, MONTH]
    for i, wire in enumerate(originals):
        assert ingest(wire, 720 + i, at + timedelta(seconds=i)) == int(i == 0)
    before = _outbox(isolated)
    assert before[0]['message'] == BULLETIN
    old, new = [('2.4%', '2.45%'), ('3.7%', '3.75%'), ('-0.6%', '+0.6%')][index]
    msg = SimpleNamespace(id=720 + index, date=at + timedelta(seconds=index),
                          message=originals[index].replace('ACTUAL ' + old, 'ACTUAL ' + new))
    now = at + timedelta(seconds=10)
    assert news_pipeline.ingest_items([message_item(msg, 'synthetic_wire', now)], now)['inserted'] == 0
    for i, pending in enumerate(_outbox(isolated)):
        assert pending['status'] == ('cancelled' if i == index else 'pending')
        assert pending['next_attempt_at'] == before[i]['next_attempt_at']
    assert news_pipeline.analyze_news_jobs(at=now)['alerts'] == 1
    due(isolated, 'pending')
    assert scanner_engine.process_telegram_outbox()['sent'] == 3
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    expected = [UNDERLYING, ANNUAL, MONTHLY]
    expected[index] = expected[index].replace('בפועל ' + old, 'בפועל ' + new)
    posts = [c.kwargs['data'] for c in dispatch.post.call_args_list]
    assert all(p['message_thread_id'] == 212 for p in posts)
    assert sorted(p['text'] for p in posts) == sorted(telegram_text(HEADING + line) for line in expected)
