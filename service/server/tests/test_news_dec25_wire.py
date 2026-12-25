from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import news_quality
from news_macro_routing import is_macro_story
from test_earnings_news_routing import dispatch
from test_sec_public_editorial import isolated
from test_news_macro_translation import market

TARIFF = ('Trump: Have just signed documents imposing a 100% tariff on anthracite coal imports '
          'that will make our coal mines boom|FJ')
HE = 'טראמפ: חתמתי זה עתה על מסמכים המטילים מכס של 100% על ייבוא פחם אנתריט שיגרום למכרות הפחם שלנו לשגשוג'
ATTACK = 'JUST IN: Crypto wallet connection platform WalletConnect suffers cyberattack exposing personal user information.'
NOTE = 'WalletConnect says there are no signs any wallet connection or transaction was compromised.'
NOTE_HE = 'WalletConnect מדווחת כי אין סימנים לכך שחיבור ארנק או עסקה כלשהי נפגעו.'


@pytest.fixture
def public_flow(monkeypatch):
    for key, value in {
        'AI_TRADER_CLOUD': 'false', 'AI_TRADER_OPERATION_MODE': 'news_only',
        'STOCK_SCANNER_GENERAL_NEWS_ENABLED': 'true', 'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
        'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': 'true', 'TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED': 'false',
    }.items():
        monkeypatch.setenv(key, value)


def translate(row, text, summary=''):
    draft = dict(title_he=text, summary_he=summary)
    if not is_macro_story(row):
        draft['interpretation_he'] = ''
    with patch('news_quality.recent_events', return_value=[]), patch('scanner_engine._ollama_json', return_value=draft) as model:
        result = news_quality.analyze_one(row)
        assert model.call_count == 1
        return result


def test_wallet_translation(public_flow):
    row = market(ATTACK, ATTACK + '\n\n' + NOTE + '\n\n@WatcherGuru')
    row['published_at'] = '2026-12-24T20:01:49Z'
    text = 'חדשות שוטפות: פלטפורמת חיבור ארנקי קריפטו WalletConnect סטתה למתקפת סייבר שחשפה מידע אישי של משתמשים'
    result = translate(row, text, NOTE_HE)
    assert result['title_he'] == text.replace('סטתה ל', 'נפלה קורבן ל')
    assert result['summary_he'] == NOTE_HE


@pytest.mark.parametrize('title, expected', [
    (TARIFF, True),
    ('US imposes a 25% tariff on steel imports', True),
    ('White House announces a 10% tariff on imports of copper', True),
    ('Acme warns of 25% tariff on steel imports', False),
    ('Trump: Acme faces a 25% tariff on steel imports', False),
    ('Coal producer says US imposes a 25% tariff on imports', False),
    ('Trump: Company raises its electricity tariff by 10%', False),
])
def test_import_duty_policy(title, expected):
    assert is_macro_story(market(title)) is expected


@pytest.mark.parametrize('digest', [True, False])
def test_policy_dispatch(public_flow, isolated, dispatch, monkeypatch, digest):
    import scanner_engine
    from news_hourly_digest import queue_or_send

    for name, value in {
        'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MACRO_NEWS_THREAD_ID': '212',
        'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true', 'TELEGRAM_NEWS_NOT_BEFORE': '',
        'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': str(digest),
        'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': str(digest),
    }.items():
        monkeypatch.setenv(name, value)
    # A digest verdict cannot be sent directly when the digest queue is off.
    monkeypatch.setenv('TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED', str(digest))
    row = market(TARIFF, TARIFF)
    row['published_at'] = '2026-12-25T00:20:52Z'
    shown = translate(row, HE)['title_he']
    assert 'פחם אנתרציט' in shown and '100%' in shown
    assert 'טראמפ' in shown and 'לפי הדיווח' in shown and '2026' not in shown
    dispatch.post.return_value.json.return_value = {
        'ok': True, 'result': {'message_id': 905, 'chat': {'id': -100123}, 'message_thread_id': 212},
    }
    at = datetime.now(timezone.utc) - timedelta(seconds=2)
    stamp = at.isoformat().replace('+00:00', 'Z')
    with isolated() as conn:
        cur = conn.cursor()
        cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,
            provider,content_hash,analysis_status) VALUES('fixture','market',?,'Synthetic','https://example.test/',
            ?,?,'telegram_channels',?,'public_translated')""", (TARIFF, stamp, stamp, 'a' * 20))
        story = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?', (cur.lastrowid,)).fetchone())
        key = f"market-news:{story['id']}:{story['content_hash']}"
        assert queue_or_send(cur, story, key, 'market_news', shown, at, title=shown)
        conn.commit()
    assert scanner_engine.process_telegram_outbox()['sent'] == 1
    dispatch.post.assert_called_once()
    data = dispatch.post.call_args.kwargs['data']
    assert data['message_thread_id'] == 212 and 'אנתרציט' in data['text']


def test_translation_repairs_need_source_support_and_are_idempotent():
    from news_copy_evidence import repair_wire_terms

    for title in (HE, 'החברה סטתה למתקפת סייבר'):
        draft = {'title_he': title}
        repair_wire_terms('Company denies a security incident', draft)
        assert draft['title_he'] == title
    draft = {'title_he': HE}
    repair_wire_terms(TARIFF, draft)
    once = draft.copy()
    repair_wire_terms(TARIFF, draft)
    assert draft == once and draft['title_he'].count('100%') == 1
    assert 'חתמתי זה עתה' in draft['title_he']
