import json
from datetime import datetime, timezone

import pytest

from news_hourly_digest import queue_or_send
from news_public_noise import public_noise_reason
from news_public_facts import message_reason
from test_news_editorial_resilience import news
from test_sec_intelligence import isolated


TITLE = ("Rocket Lab Just Closed Its $8 Billion Iridium Deal. Here's What the Combined Company "
         "Earns -- and What I'd Pay for the Stock.")
HE = 'Rocket Lab סגרה זה עתה את עסקת Iridium בשווי 8 מיליארד דולר; הנה מה שהחברה המאוחדת מרוויחה וכמה הייתי משלם על המניה'
COPY = 'Rocket Lab השלימה את רכישת Iridium תמורת 8 מיליארד דולר'
NOW = datetime(2026, 12, 28, 1, 30, tzinfo=timezone.utc)
FRESH = 'Rocket Lab today completed its acquisition of Iridium for $8 billion.'
OLD = 'Rocket Lab closed the Iridium deal on December 17, 2026.'


def item(title=TITLE, lead='', **more):
    return dict(dict(id=1, ticker='IRDM', scope='universe', provider='yahoo_priority',
                     title=title, publisher='Motley Fool', published_at='2026-12-27T23:20:02Z',
                     source_kind='headline_summary' if lead else 'headline_metadata',
                     headline_only=int(not lead), source_facts_json=json.dumps({'source_excerpt': lead})), **more)


@pytest.mark.parametrize('lead, copy, expected', [
    ('', HE, False), ('', COPY, False), (OLD, COPY, False),
    (FRESH, COPY, True), (FRESH, HE, False),
    ('On December 27, 2026, Rocket Lab completed its acquisition of Iridium.', COPY, True),
    (FRESH.replace('Iridium', 'OtherCo'), COPY, False),
    (FRESH.replace('Rocket Lab', 'OtherCo'), COPY, False),
    (FRESH + ' ' + OLD, COPY, False),
    (FRESH.replace('$8 billion', '$6 billion'), COPY, False),
    (FRESH.replace('$8 billion', 'USD 8,000 million'), COPY, True),
    (FRESH.replace('$8 billion', '€8 billion'), COPY, False),
    (FRESH + ' The transaction closed on December 17.', COPY, False),
    (FRESH + ' The transaction officially closed on December 17.', COPY, False),
    (FRESH + ' The transaction was completed December 17.', COPY, False),
    (FRESH.replace('for $8', 'for approximately $6'), COPY, False),
    (FRESH.replace(' for $8 billion.', ', a $6 billion transaction.'), COPY, False),
    (FRESH.replace(' for $8 billion.', ', an $8 billion transaction.'), COPY, True),
    (FRESH + ' The transaction was officially completed December 27.', COPY, True),
    (FRESH + ' The deal was completed on December 27.', COPY, True),
    (FRESH + ' A separate transaction closed on December 17.', COPY, True),
])
def test_real_queue(news, isolated, lead, copy, expected, monkeypatch):
    monkeypatch.setenv('TELEGRAM_STOCK_NEWS_THREAD_ID', '21')
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), item(lead=lead), 'stock-news:1:v1',
                                  'stock_news', copy, NOW, title=copy, tickers=('RKLB',))) == expected


@pytest.mark.parametrize('lead, allow', [
    ('Rocket Lab closed its Iridium deal on December 27.', True),
    ('Rocket Lab completed the acquisition of Iridium on 2026-12-17.', False),
    ('Rocket Lab closed the Iridium deal in December. Today it disclosed earnings.', False),
    ('Rocket Lab announced today that it closed the Iridium deal on December 17.', False),
    ('Today analysts reviewed how Rocket Lab closed its Iridium deal.', False),
    ('Rocket Lab expects to close the Iridium deal today.', False),
    ('Rocket Lab closed the Iridium deal on December 28, 2026.', False),
    ('Rocket Lab closed the Iridium deal on December 17. A new valuation was published today.', False),
])
def test_dates(news, lead, allow):
    assert (public_noise_reason(item(lead=lead)) is None) == allow


def test_timezones_and_provenance(news):
    row = item(lead='Rocket Lab closed its Iridium deal on December 27, 2026.')
    assert not public_noise_reason(dict(row, published_at='2026-12-28T01:20:02+02:00'))
    assert public_noise_reason(dict(row, published_at=None))
    assert public_noise_reason(dict(row, source_excerpt=OLD))
    assert public_noise_reason(item(lead=OLD, source_excerpt=FRESH))


def test_attribution(news):
    assert message_reason(item(lead=FRESH), HE)
    assert not message_reason(item(lead=FRESH), COPY + '. לדעת הכותב, השווי תלוי ברווחי החברה.')


def test_distinct_development(news):
    assert public_noise_reason(item('Nova Just Completed Its Merger With Orchid', provider='scanner_yahoo'))
    assert not public_noise_reason(item('Nova Just Completed Its Merger With Orchid',
                                        'Nova completed its merger with Orchid today.'))
    assert not public_noise_reason(item('Nova completes acquisition of Orchid'))
    for title in ('Nova raises guidance after closing Orchid deal last month',
                  'Nova reports first combined earnings following its acquisition of Orchid',
                  'What the December 17 acquisition of Iridium means for Rocket Lab valuation',
                  'Nova closed a financing round today'):
        assert not public_noise_reason(item(title, OLD))


def test_statement_time_is_not_event_time(news):
    statement = 'Rocket Lab announced today that it completed its acquisition of Iridium'
    assert public_noise_reason(item(lead=statement + '.'))
    assert public_noise_reason(item(lead=statement + ' on December 17.'))
    assert not public_noise_reason(item(lead=statement + ' on December 27.'))


def test_visibly_dated_valuation(news):
    title = 'Rocket Lab closed its Iridium deal on December 17, 2026. Here’s what it means for valuation'
    assert not public_noise_reason(item(title, OLD))
    assert public_noise_reason(item(title, FRESH))


@pytest.mark.parametrize('price, expected', [
    ('$8bn', True), ('US$8.0 billion', True), ('USD 8,000 million', True),
    ('$8,000,000,000', True), ('$8 billion in cash', True), ('$8 million', False),
    ('$6B', False), ('CAD 8bn', False), ('C$8 billion', False), ('£8 billion', False),
    ('$8 billion for the company', True), ('$8 per share', True),
])
def test_total_price(news, price, expected):
    assert (public_noise_reason(item(lead=FRESH.replace('$8 billion', price))) is None) == expected


@pytest.mark.parametrize('tail, allowed', [
    ('The transaction closed on December 17.', False),
    ('The acquisition of Iridium closed on December 17.', False),
    ('The $8 billion transaction was finalized on December 17.', False),
    ('The $6 billion transaction closed today.', False),
    ('The acquisition of Cedar closed on December 17.', True),
    ('A separate deal closed on December 17. The deal was worth $6 billion.', True),
    ('The acquisition was completed on 2026-12-17.', False),
    ('On December 17, the deal closed.', False),
    ('The deal closed last month.', False),
    ('The transaction was announced on December 17.', True),
    ('The transaction closed today.', True),
    ('The deal was valued at $6 billion.', False),
    ('The deal was valued at $8bn.', True),
    ('The combined company earned $6 billion last year.', True),
    ('Nova completed its acquisition of Cedar for $6 billion on December 17.', True),
    ('Rocket Lab closed its Orchid deal on December 17. The transaction was worth $6 billion.', True),
    ('Rocket Lab closed its Iridium deal on December 17.', False),
])
def test_scoped_followups(news, tail, allowed):
    assert (public_noise_reason(item(lead=FRESH + ' ' + tail)) is None) == allowed


def test_no_borrowed_dates_or_amounts(news):
    first = 'Nova completed the Orchid merger. The transaction closed today.'
    assert public_noise_reason(item(lead=first))
    assert public_noise_reason(item(lead='Rocket Lab closed its Iridium deal. ' + first))
    assert not public_noise_reason(item(lead='Rocket Lab closed its Iridium deal. The transaction closed today.'))
    assert public_noise_reason(item(lead=FRESH, source_excerpt='The transaction closed on December 17.'))
    assert public_noise_reason(item(lead=FRESH, source_excerpt=FRESH.replace('$8', '$6')))
    assert public_noise_reason(item(lead=FRESH.replace('for $8 billion', 'on December 27 for $6 billion')))


def test_explicit_valuation_basis(news):
    title = 'Nova just completed its $8 billion enterprise value acquisition of Cedar'
    fresh = 'Nova today completed its acquisition of Cedar for $8 billion in enterprise value.'
    equity = ' The transaction has an equity value of $6 billion.'
    assert not public_noise_reason(item(title, fresh + equity))
    assert public_noise_reason(item(title, fresh.replace('$8', '$7') + equity))
    assert public_noise_reason(item(title, fresh + equity.replace('an equity', 'an enterprise')))
    assert not public_noise_reason(item(title, fresh + ' The deal was valued at $6 billion in equity value.'))


@pytest.mark.parametrize('closing', [
    'The transaction officially closed', 'The deal was completed',
    'The acquisition was formally finalized on', 'The merger closed on',
])
@pytest.mark.parametrize('day, allowed', [(17, False), (27, True)])
def test_closing_dates_in_following_sentence(news, closing, day, allowed):
    lead = FRESH + f' {closing} December {day}, 2026.'
    assert (public_noise_reason(item(lead=lead)) is None) == allowed


@pytest.mark.parametrize('amount, expected', [('$8B', True), ('$6B', False)])
@pytest.mark.parametrize('phrase', [
    'for approximately {}', 'for about {}', 'in a {} deal',
    'valued at roughly {}', 'a transaction worth {}', 'a {} acquisition',
])
def test_price_in_closing_clause(news, phrase, amount, expected):
    lead = 'Rocket Lab today completed its acquisition of Iridium, ' + phrase.format(amount) + '.'
    assert (public_noise_reason(item(lead=lead)) is None) == expected
