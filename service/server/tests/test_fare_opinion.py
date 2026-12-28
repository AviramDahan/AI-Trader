import json
from datetime import datetime, timezone

import pytest

from news_hourly_digest import delivery_message, queue_or_send, render
from news_only_editorial import qualified_copy
from news_public_facts import message_reason
from test_news_editorial_resilience import news
from test_sec_intelligence import isolated

TITLE = 'Tilson Flips to Cybercab Bull. Uber Has a Problem: Austin Cybercab Fares Fell 28% in a Day'
BAD = 'Tilson הופך לבעל סימנים חיוביים על Cybercab: ל-Uber יש בעיה: מחירי ה-Cybercab באוסטין ירדו ב-28% ביום אחד'
NOW = datetime(2026, 12, 28, 12, 13, tzinfo=timezone.utc)


def item():
    return dict(id=1, ticker='BB', scope='universe', provider='yahoo_priority',
                title=TITLE, publisher='TIKR', published_at='2026-12-28T10:20:49Z',
                source_kind='headline_metadata', headline_only=1,
                source_facts_json=json.dumps({'source_excerpt': ''}))


def test_real_outbox(news, isolated, monkeypatch):
    monkeypatch.setenv('TELEGRAM_STOCK_NEWS_THREAD_ID', '21')
    with isolated() as conn:
        conn.execute("""INSERT INTO scanner_news(id,fingerprint,scope,title,title_he,publisher,url,published_at,
            fetched_at,provider,content_hash,analysis_status,quality_version,ticker,verified_tickers_json)
            VALUES(1,'fixture','universe',?,?,'TIKR','https://example.test/',?,?,'yahoo_priority','v1',
                   'analyzed',4,'BB','["UBER"]')""", (TITLE, BAD, item()['published_at'], NOW.isoformat()))
        assert queue_or_send(conn.cursor(), item(), 'stock-news:1:v1', 'stock_news', BAD,
                             NOW, title=BAD, tickers=('UBER',))
        payload = json.loads(conn.execute("SELECT message FROM scanner_telegram_outbox "
                                          "WHERE event_type='news_digest'").fetchone()[0])
        assert payload['destination'] == 'market_news'
        text = render('hourly', NOW, payload['articles'], single=True)
        assert 'Tilson' in text and 'Cybercab' in text and 'Uber' in text
        assert 'עמדה חיובית' in text and 'לפי הכתבה' in text
        assert '28%' not in text and 'מחירי' not in text and 'המלצ' not in text
        assert not message_reason(item(), text)
        page = dict(conn.execute("SELECT * FROM scanner_telegram_outbox WHERE event_type='news_digest'").fetchone())
        due = datetime.fromisoformat(payload['due'].replace('Z', '+00:00'))
        destination, shown = delivery_message(conn, page, due)
        assert destination == 'market_news' and 'עמדה חיובית' in shown and '28%' not in shown
        payload['articles'][0]['title'] = BAD
        assert delivery_message(conn, dict(page, message=json.dumps(payload)), due) is None


def test_unsafe_saved_copy(news):
    assert message_reason(item(), BAD)


def test_public_translation(news, monkeypatch):
    import news_quality
    monkeypatch.setattr(news_quality, 'recent_events', lambda *a, **kw: [])
    monkeypatch.setattr(news_quality, 'news_call', lambda *a, **kw: pytest.fail('unexpected provider'))
    result = news_quality.translate_public_news(item(), explain=True)
    assert result['title_he'] == qualified_copy(TITLE, BAD, '')[0]
    assert result['summary_he'] == result['interpretation_he'] == ''
    assert not result.get('_impact_review')


@pytest.mark.parametrize('subject, action', [
    ('Avery Turns Bullish on Nova', 'חיובית'),
    ('Kay Lee Turns Bearish on Nova', 'שלילית'),
    ('Chen Flips to Nova Bear', 'שלילית'),
])
@pytest.mark.parametrize('metric', ['Taxi Fares Fell 12% in a Day', 'Bookings Rose 15%', 'Sales Jumped 4.3%'])
def test_separable_opinion(subject, action, metric):
    source = subject + ': ' + metric
    text, detail = qualified_copy(source, 'טיוטה', 'היום')
    assert action in text and 'Nova' in text and subject.split()[0] in text
    assert not detail and '%' not in text and 'דירוג' not in text


@pytest.mark.parametrize('source', [
    'Nova cuts vehicle prices by 28%',
    'How Nova fares against its competitors',
    'Broker upgrades Nova to Buy, raises price target to $100',
    'Nova reports today that trip fares fell 28%',
    'Avery Turns Bullish on Nova: Today Bookings Rose 3%',
    'Avery Turns Bullish on Nova: Sales Rose 3% on December 4',
    'Avery Turns Bullish on Nova: Tracker says Austin fares fell 28% to $2.35 per mile on Dec 4',
])
def test_do_not_rewrite(source):
    assert qualified_copy(source, 'כותרת', 'פירוט') == ('כותרת', 'פירוט')


def test_fares_are_not_vehicle_prices():
    from news_copy_evidence import copy_feedback
    fresh = 'Tracker says Austin ride fares fell 28% to $2.35 per mile on Dec 4'
    assert not copy_feedback(fresh, '', 'לפי נתוני המעקב ב־4 בדצמבר תעריפי הנסיעה ירדו ב־28% ל־2.35 דולר למייל')
    assert copy_feedback(fresh, '', 'מחירי הרכב ירדו ב־28%')
    assert not copy_feedback('Nova cuts vehicle prices by 28%', '', 'מחירי הרכב ירדו ב־28%')
    assert not copy_feedback('How Nova fares against competitors', '', 'ביצועי החברה מול המתחרות')


@pytest.mark.parametrize('before, after', [
    ('לפי נתוני המעקב', 'לפי החברה'), ('ב־4 בדצמבר', 'היום'), ('ב־4 בדצמבר', 'ב־28 בדצמבר'),
    ('למייל', 'לקילומטר'), ('2.35', '2.53'), ('תעריפי הנסיעה', 'מחירי הרכב'),
])
def test_dated_quote(before, after):
    from news_copy_evidence import copy_feedback
    source = 'Tracker says Austin ride fares fell 28% to $2.35 per mile on Dec 4'
    hebrew = 'לפי נתוני המעקב ב־4 בדצמבר תעריפי הנסיעה ירדו ב־28% ל־2.35 דולר למייל'
    assert not copy_feedback(source, '', hebrew)
    assert copy_feedback(source, '', hebrew.replace(before, after))


def test_excerpt_only_fare(news):
    headline = 'Tilson Turns Bullish on Cybercab After Austin Ride'
    excerpt = 'An Austin tracker says Cybercab fares fell 28% to $2.35 per mile on Dec 4'
    row = dict(item(), title=headline, headline_only=0, source_kind='headline_summary',
               source_facts_json=json.dumps({'source_excerpt': excerpt}))
    opinion = 'טילסון עבר לעמדה חיובית לגבי סייברקאב לאחר הנסיעה באוסטין'
    correct = 'לפי נתוני המעקב ב־4 בדצמבר תעריפי הנסיעה ירדו ב־28% ל־2.35 דולר למייל'
    assert not message_reason(row, opinion)
    assert not message_reason(row, opinion + '. ' + correct)
    for bad in ('מחירי הרכב ירדו ב־28%', 'מחיר המכונית נחתך', 'ירידה של 28%',
                correct.replace('ירדו', 'עלו'), correct.replace('28%', '82%')):
        assert message_reason(row, opinion + '. ' + bad)
