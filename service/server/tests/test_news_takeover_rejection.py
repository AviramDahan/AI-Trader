"""Public headline forms plus a reconstructed Yahoo path. No captured provider
payload: only the reversed Hebrew text and the displayed amount were observed.
"""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from test_earnings_news_routing import dispatch
from test_news_au_unemployment import setup_news
from test_sec_public_editorial import isolated
from news_takeover_rejection import standalone_rejection
from telegram_presentation import telegram_text

BAD = 'אלטריה וטבקו יפן דחו את הצעת הרכישה של אימפריאל ברנדס בסך 36.77 מיליארד דולר'
BID = "Altria, Japan Tobacco's $36.77 Billion Takeover Bid Rejected by Imperial Brands"
TARGET_ONLY = "Altria, Japan Tobacco's $36.77 Billion Bid for Imperial Brands Rejected"
ACTIVE = 'Imperial Brands Rejects $36.77 Billion Takeover Bid From Altria and Japan Tobacco'
GOOD = 'אימפריאל ברנדס דחתה את הצעת הרכישה של אלטריה וג׳פן טבאקו'
PRICE = ' בסך 36.77 מיליארד דולר'


@pytest.mark.parametrize('title,expected', [
    # Public headline controls (Yahoo Dec 16 and WSJ Dec 17); no borrowed price or bidder.
    ('Imperial Brands Rejects a Takeover Bid From Altria and Japan Tobacco', GOOD),
    ('Imperial Brands Rejects Latest $36 Billion Takeover Approach From Altria Consortium',
     'אימפריאל ברנדס דחתה את הפנייה האחרונה של קונסורציום אלטריה לרכישתה בסך 36 מיליארד דולר'),
    ('Imperial Brands Rejects $36 Billion Acquisition Offer From Altria, Japan Tobacco',
     GOOD + ' בסך 36 מיליארד דולר'),
    ("Imperial Brands rejected Altria and Japan Tobacco’s second £28.80bn takeover proposal.",
     'אימפריאל ברנדס דחתה את הצעת הרכישה השנייה של אלטריה וג׳פן טבאקו בסך 28.80 מיליארד ליש״ט'),
    ('Altria, Japan Tobacco Have €21.5B Buyout Offer Rejected by Imperial Brands', GOOD + ' בסך 21.5 מיליארד אירו'),
    (BID.upper(), GOOD + PRICE),
])
def test_preserves_exact_parties_round_and_value(title, expected):
    assert standalone_rejection(dict(title=title, source_excerpt=title)).hebrew() == expected


@pytest.mark.parametrize('title', [
    ACTIVE.replace('Rejects', change) for change in
    ('May Reject', 'Reportedly Rejects', 'Has Not Rejected', 'Accepts', 'Considers', 'Is Expected to Reject')
] + [
    ACTIVE + '?', ACTIVE + '; a higher offer is being considered', 'Sources: ' + BID,
    BID.replace('$', 'A$'), BID.replace('Billion', 'Million'), BID.replace('Billion', 'Per Share'),
    BID.replace('Altria', 'Another Bidder'), BID.replace('Imperial Brands', 'Regulators'),
    "Altria and Japan Tobacco Reject Imperial Brands' $36.77 Billion Takeover Offer",
])
def test_never_infer_roles_or_status_from_ticker_or_partial_match(title):
    assert standalone_rejection(dict(title=title, source_excerpt='')) is None
    assert standalone_rejection(dict(title=BID, source_excerpt=title)) is None


def configure(monkeypatch, dispatch, gate=True):
    import news_pipeline

    setup_news(monkeypatch, dispatch)
    monkeypatch.setenv('TELEGRAM_STOCK_NEWS_THREAD_ID', '123')
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', str(gate).lower())
    monkeypatch.setattr(news_pipeline, '_company_for_ticker', lambda *_: 'Altria Group, Inc.')
    dispatch.post.return_value.json.return_value = {
        'ok': True, 'result': {'message_id': 999, 'chat': {'id': -100123}, 'message_thread_id': 123}}


def ingest(title, at, article='bid'):
    import news_pipeline
    from news_events.yahoo_metadata import normalize_news

    raw = dict(title=title, link='https://example.invalid/' + article, providerPublishTime=int(at.timestamp()),
               publisher='Synthetic wire', relatedTickers=['MO'])
    item, = normalize_news({'news': [raw]}, 'MO', 'Altria Group, Inc.', 168, at.timestamp())
    item.update(provider='yahoo_priority', source_kind='headline_metadata', scope='universe', headline_only=True)
    assert news_pipeline.ingest_items([item], at)['inserted'] == 1
    result = news_pipeline.analyze_news_jobs(at=at)
    assert result['analyzed'] == 1 and not result['errors'], result
    assert news_pipeline.ingest_items([item], at)['duplicates'] == 1
    return result['alerts']


@pytest.mark.parametrize('gate,title,expected', [
    (True, BID, GOOD + PRICE),
    (True, TARGET_ONLY, 'נדחתה ההצעה של אלטריה וג׳פן טבאקו לרכישת אימפריאל ברנדס' + PRICE),
    (False, ACTIVE, GOOD + PRICE),
    (True, ACTIVE, None),  # This form still requires publication review.
])
def test_synthetic_single_post_keeps_gate_and_destination(isolated, dispatch, monkeypatch, gate, title, expected):
    import scanner_engine

    configure(monkeypatch, dispatch, gate)
    count = int(bool(expected))
    assert ingest(title, datetime.now(timezone.utc) - timedelta(seconds=5)) == count
    assert scanner_engine.process_telegram_outbox() == {'sent': count, 'failed': 0}
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    scanner_engine._ollama_json.assert_not_called()
    assert dispatch.post.call_count == count
    if expected:
        data = dispatch.post.call_args.kwargs['data']
        assert str(data['message_thread_id']) == '123'
        assert data['text'] == telegram_text('📰 MO · ' + expected)
    with isolated() as conn:
        for table in ('scanner_orders', 'scanner_trades', 'scanner_signals', 'scanner_fills'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0


def test_previously_queued_inversion_is_not_delivered(isolated, dispatch, monkeypatch):
    import scanner_engine

    configure(monkeypatch, dispatch)
    assert ingest(BID, datetime.now(timezone.utc) - timedelta(seconds=5)) == 1
    with isolated() as conn:
        row = conn.execute("SELECT id,message FROM scanner_telegram_outbox WHERE event_type='news_digest'").fetchone()
        payload = json.loads(row['message'])
        payload['articles'][0]['title'] = BAD.replace('אלטריה', '\u2066אלטריה\u2069')
        conn.execute('UPDATE scanner_telegram_outbox SET message=? WHERE id=?', (json.dumps(payload), row['id']))
    assert scanner_engine.process_telegram_outbox()['sent'] == 0
    dispatch.post.assert_not_called()


def test_additional_facts_use_normal_editor_and_repair_inversion(isolated, dispatch, monkeypatch):
    import news_quality
    import scanner_engine

    configure(monkeypatch, dispatch)
    row = dict(id=901, title=BID, scope='universe', ticker='MO', published_at='2026-12-17T11:00:00Z',
               source_facts_json=json.dumps({'source_excerpt': 'The companies may return with a new proposal.'}))
    detail = 'ייתכן שהחברות ישובו עם הצעה חדשה.'
    model = Mock(side_effect=[dict(title_he=title, summary_he=detail, interpretation_he='')
                              for title in (BAD, GOOD + PRICE)])
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    result = news_quality.translate_public_news(row, explain=True)
    assert result['title_he'] == GOOD + PRICE and result['summary_he'] == detail
    assert model.call_count == 2
    assert 'editor_feedback' in model.call_args.args[1]


@pytest.mark.parametrize('update', [
    BID.replace('$', '£'), BID.replace('$', '€'), BID.replace('36.77', '36.78'), BID.replace('$', 'Third $'),
])
def test_changed_terms_survive_an_incorrect_duplicate_vote(isolated, dispatch, monkeypatch, update):
    import scanner_engine

    configure(monkeypatch, dispatch)
    at = datetime.now(timezone.utc) - timedelta(seconds=10)
    assert ingest(BID, at) == 1
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    with isolated() as conn:
        prior = conn.execute('SELECT id FROM scanner_news').fetchone()['id']
    model = Mock(return_value={'duplicate_of': prior, 'material_new_fact': False})
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    assert ingest(update, at + timedelta(seconds=3), 'later') == 1
    model.assert_called_once()
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    assert dispatch.post.call_args.kwargs['data']['text'] == telegram_text(
        '📰 MO · ' + standalone_rejection(dict(title=update)).hebrew())


@pytest.mark.parametrize('title,duplicate', [
    (ACTIVE, True), (BID.replace("'", "’"), True), (BID.replace('Rejected', 'Approved'), False),
    (BID.replace('Rejected', 'May Be Rejected'), False), (TARGET_ONLY, False),
])
def test_equivalent_role_rewrites_but_not_changed_status_can_deduplicate(monkeypatch, dispatch, title, duplicate):
    import news_quality
    import scanner_engine

    configure(monkeypatch, dispatch)
    monkeypatch.setattr(news_quality, 'recent_events', lambda *_a, **_k: [dict(id=123, title=BID)])
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(return_value=dict(duplicate_of=123, material_new_fact=False)))
    assert news_quality._public_duplicate({}, dict(title=title, source_excerpt='')) == (123 if duplicate else 0)


def test_guard_requires_source_evidence_and_both_bidders():
    from news_takeover_rejection import reversed_roles

    assert reversed_roles(BID, BAD)
    assert not reversed_roles(ACTIVE + '?', BAD)
    assert not reversed_roles(BID, BAD.replace('דחו', 'לא דחו'))
    assert not reversed_roles(BID, BAD.replace('טבקו יפן', 'חברה אחרת'))
