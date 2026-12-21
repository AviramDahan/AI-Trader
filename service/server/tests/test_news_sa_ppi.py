"""Reconstructed SA wire; the observed Hebrew copy is not upstream evidence."""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from news_macro_bulletins import releases
from news_public_facts import UNGROUNDED, message_reason
from news_sa_ppi import repair_ppi_label
from telegram_presentation import telegram_text
from test_earnings_news_routing import dispatch
from test_news_au_unemployment import ingest, setup_news
from test_sec_public_editorial import isolated


MONTHLY = 'South Africa PPI (M/M) Nov: -0.2% (est 0.3%; prev 1.7%)'
ANNUAL = '- PPI (Y/Y): 7.9% (est 8.5%; prev 8.1%)'
WIRE = MONTHLY + '\n' + ANNUAL + '\n(@synthetic_wire)'
BAD = ('מדד המחירים לצרכנים (PPI) של דרום אפריקה (חודשי) בנובמבר: 0.2%- (צפוי: 0.3%; קודם: 1.7%)\n'
       'מדד המחירים לצרכנים (PPI) (שנתי): 7.9% (צפוי: 8.5%; קודם: 8.1%)')
GOOD = BAD.replace('מדד המחירים לצרכנים', 'מדד מחירי היצרן')


def _facts(wire):
    return dict(title=wire.splitlines()[0], source_excerpt=wire)


def _draft(text):
    title, _, summary = text.partition('\n')
    return dict(title_he=title, summary_he=summary)


@pytest.mark.parametrize('wire', [
    WIRE, WIRE.upper(), '❗️ 🇿🇦 ' + WIRE, WIRE.replace('-0.2', '−0.2'),
    WIRE.replace('South Africa PPI', 'South African Producer Price Index (PPI)'),
    WIRE.replace('(M/M) Nov:', 'MOM ACTUAL').replace('(Y/Y):', 'YOY ACTUAL'),
])
def test_ppi_repairs_both_labels_only_and_does_not_enable_cross_relay_grouping(wire):
    facts, draft = _facts(wire), _draft(BAD)
    repair_ppi_label(facts, draft)
    repair_ppi_label(facts, draft)
    assert draft == _draft(GOOD) and facts == _facts(wire)
    assert releases(facts['title'], wire) == ()


@pytest.mark.parametrize('wire,shown', [
    (WIRE.replace('PPI', 'CPI'), BAD.replace('PPI', 'CPI')),
    (WIRE.replace('South Africa ', ''), BAD),
    (WIRE.replace('South Africa', 'Germany'), BAD),
    ('Correction: ' + WIRE, BAD),
    ('Shares rise after ' + WIRE, BAD),
    (WIRE.replace('PPI', 'PPI Holdings'), BAD),
    (WIRE.replace('- PPI', '- CPI'), GOOD.splitlines()[0] + '\nמדד המחירים לצרכן (CPI) (שנתי): 7.9%'),
    (WIRE, GOOD),
])
def test_cpi_ambiguous_and_other_sources_are_never_relabelled(wire, shown):
    draft = _draft(shown)
    repair_ppi_label(_facts(wire), draft)
    assert draft == _draft(shown)


@pytest.mark.parametrize('wire,shown', [
    (WIRE.replace('PPI', 'CPI'), BAD),
    (WIRE.replace('PPI', 'Consumer Price Index (PPI)'), BAD),
    (WIRE.replace('PPI', 'Producer Price Index (CPI)'), BAD),
    (WIRE.replace('- PPI', '- CPI'), BAD),
    (WIRE.replace('- PPI', '- Germany PPI'), BAD),
    (WIRE.replace('(Y/Y)', '(M/M)'), BAD),
    (WIRE.replace('(Y/Y)', '(Y/Y) Oct'), BAD),
    (WIRE + '\nRevision: 7.7%', BAD),
    (WIRE + ' ' * 2000, BAD),
    (MONTHLY, BAD),
    (WIRE, BAD.replace('0.2%-', '0.2%')),
    (WIRE, BAD.replace('0.2%-', '-0.2%-')),
    (WIRE, BAD.replace('0.2%-', '1,0.2%-')),
    (WIRE, BAD.replace('8.5%', '8.6%')),
    (WIRE, BAD.replace('8.5%', '8.1%').replace('קודם: 8.1%', 'קודם: 8.5%')),
    (WIRE, BAD.replace('(PPI)', '(CPI)', 1)),
])
def test_mixed_or_inconsistent_copy_needs_normal_editor_correction(wire, shown):
    draft = _draft(shown)
    with pytest.raises(ValueError, match='news_public_financial_term_mismatch'):
        repair_ppi_label(_facts(wire), draft)
    assert draft == _draft(shown)


@pytest.mark.parametrize('minus', ['-', '−'])
def test_same_source_check_preserves_leading_minus_and_decimal_precision(minus):
    title = 'SOUTH AFRICA PPI MOM ACTUAL -1.20% (FORECAST 0.0%, PREVIOUS 2.1%) $MACRO|FJ'
    text = f'מדד המחירים לצרכן (PPI) של דרום אפריקה: {minus}1.20% (צפי 0%; קודם 2.1%)'
    draft = _draft(text)
    repair_ppi_label(_facts(title), draft)
    assert draft == _draft(text.replace('מדד המחירים לצרכן', 'מדד מחירי היצרן'))


@pytest.mark.parametrize('gate', [True, False])
@pytest.mark.parametrize('split', [True, False])
def test_sa_ppi_keeps_one_macro_notice_and_all_six_values(isolated, dispatch, monkeypatch, gate, split):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', str(gate).lower())
    model = Mock(return_value=_draft(BAD) if split else dict(title_he=BAD, summary_he=''))
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    at = datetime.now(timezone.utc) - timedelta(seconds=20)
    assert ingest(WIRE, 701, at) == 1
    model.assert_called_once()
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212
    assert data['text'] == telegram_text('📰 ' + (GOOD.replace('\n', '\n\n') if split else GOOD))
    with isolated() as conn:
        row = conn.execute('SELECT title,source_facts_json FROM scanner_news').fetchone()
        assert row['title'] == MONTHLY and json.loads(row['source_facts_json'])['source_excerpt'] == WIRE
        for table in ('scanner_signals', 'scanner_orders', 'scanner_trades'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0


def test_stale_consumer_label_in_summary_is_not_dispatched(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(return_value=_draft(GOOD)))
    at = datetime.now(timezone.utc) - timedelta(seconds=20)
    assert ingest(WIRE, 703, at) == 1
    stale = telegram_text('📰 ' + GOOD.splitlines()[0] + '\n\n' + BAD.splitlines()[1])
    assert message_reason(dict(title=MONTHLY), stale) == UNGROUNDED
    with isolated() as conn:
        conn.execute("UPDATE scanner_telegram_outbox SET message=? WHERE status='pending'", (stale,))
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_not_called()
    with isolated() as conn:
        row = conn.execute('SELECT status,last_error FROM scanner_telegram_outbox').fetchone()
        assert row['status'] == 'cancelled' and UNGROUNDED in row['last_error']


def test_genuine_consumer_release_is_unchanged(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    wire = 'South Africa CPI (Y/Y) Nov: 5.4% (est 5.3%; prev 5.2%)'
    text = 'מדד המחירים לצרכן (CPI) של דרום אפריקה (שנתי) בנובמבר: 5.4% (צפי 5.3%; קודם 5.2%)'
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(return_value=_draft(text)))
    at = datetime.now(timezone.utc) - timedelta(seconds=20)
    assert ingest(wire, 704, at) == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212
    assert data['text'] == telegram_text('📰 ' + text)


def test_inconsistent_draft_uses_editor_retry_without_changing_figures(isolated, dispatch, monkeypatch):
    import scanner_engine

    setup_news(monkeypatch, dispatch)
    first = _draft(BAD.replace('0.2%-', '0.2%'))
    model = Mock(side_effect=[first, _draft(BAD)])
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    at = datetime.now(timezone.utc) - timedelta(seconds=20)
    assert ingest(WIRE, 705, at) == 1
    assert model.call_count == 2
    assert model.call_args.args[1]['previous_draft'] == first
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    dispatch.post.assert_called_once()
    assert dispatch.post.call_args.kwargs['data']['text'] == telegram_text('📰 ' + GOOD.replace('\n', '\n\n'))
