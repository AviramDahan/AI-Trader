"""Public dividend fixtures only. All queue writes use temporary SQLite."""
import json
from datetime import datetime, timezone

import pytest

from news_hourly_digest import queue_or_send
from news_public_noise import public_noise_reason
from news_publication_gate import decide
from news_public_facts import message_reason
from test_news_editorial_resilience import news
from test_sec_intelligence import isolated


TITLE = 'Mastercard Just Raised Its Quarterly Dividend to $1 but Visa Is Growing Its Payout Faster'
HE = 'Mastercard רק כעת העלתה את הדיבידנד הרבעוני שלה ל-1 דולר, אך Visa מגדילה את התשלום שלה מהר יותר'
NOW = datetime(2026, 12, 27, 16, 51, 47, tzinfo=timezone.utc)
LEAD = 'Mastercard (NYSE: MA) today raised its quarterly dividend from $0.87 to $1 per share.'
OLD = 'On December 1, 2026, Mastercard declared a quarterly dividend of $1 per share, payable February 9, 2027 to holders of record January 8, 2027.'


@pytest.fixture(autouse=True)
def shared_general_topic(monkeypatch):
    monkeypatch.setenv('TELEGRAM_STOCK_NEWS_THREAD_ID', '21')


def story(title=TITLE, lead='', **kw):
    return dict(dict(id=1, ticker='MA', scope='universe', provider='yahoo_priority',
                     publisher='24/7 Wall St.', title=title, headline_only=int(not lead),
                     url='https://finance.yahoo.com/markets/stocks/articles/mastercard-just-raised-quarterly-dividend-140731715.html',
                     source_kind='headline_summary' if lead else 'headline_metadata',
                     source_facts_json=json.dumps({'source_excerpt': lead}),
                     published_at='2026-12-27T14:07:31Z'), **kw)


@pytest.mark.parametrize('lead, allowed', [
    ('', False), (OLD, False), (LEAD, True),
    ('Mastercard today declared a quarterly dividend of $0.87, payable February 9.', False),
    ('Mastercard today raised its quarterly dividend to $1 from $1.25.', False),
    ('Mastercard today declared a quarterly dividend of $1.00, payable February 9.', True),
    ('Mastercard today raised its quarterly dividend to $1 from $0.87.', True),
    (LEAD.replace('today', 'on December 27, 2026'), True),
    (LEAD.replace('today', 'on December 1, 2026'), False),
    (LEAD.replace('today ', '').replace('per share.', 'per share, payable today.'), False),
    ('Mastercard raised its dividend to $1. The date of record is December 27, 2026.', False),
    ('Visa today raised its quarterly dividend to $1.', False),
    (LEAD.replace('NYSE: MA', 'NYSE: V'), False),
    (LEAD.replace('to $1', 'to $1.25'), False),
    (LEAD.replace('raised', 'cut'), False),
    (LEAD.replace('today', 'on December 28, 2026'), False),
])
def test_dividend_delivery(news, isolated, lead, allowed):
    row = story(lead=lead)
    with isolated() as conn:
        queued = queue_or_send(conn.cursor(), row, 'stock-news:1:v1', 'stock_news', HE,
                               NOW, title=HE, tickers=('MA',))
        assert bool(queued) == allowed
    assert (decide(row, 'market_news').disposition in ('direct', 'digest')) == allowed


@pytest.mark.parametrize('direct, retained', [(LEAD, OLD), (OLD, LEAD)])
def test_conflicting_sources(news, direct, retained):
    assert public_noise_reason(story(lead=retained, source_excerpt=direct, provider='scanner_yahoo'))


def test_not_issuer_specific(news):
    row = story('Orchid Just Boosted Its Annual Dividend to $2 While Cedar Offers a Higher Yield', ticker='ORC')
    assert public_noise_reason(row)
    assert not public_noise_reason(dict(row, source_excerpt='Orchid today boosted its annual dividend to $2.'))
    assert public_noise_reason(dict(row, published_at=None, source_excerpt='Orchid today boosted its annual dividend to $2.'))


@pytest.mark.parametrize('title', [
    'Mastercard declares a quarterly cash dividend of $1 per share',
    'Mastercard today increased its quarterly dividend to $1',
    'On December 27, 2026, Mastercard raised its dividend to $1',
    'Mastercard raised its dividend on December 1, 2026, but Visa is growing its payout faster',
    'How Mastercard and Visa dividend growth compared in 2025',
    'Darden Raised Its Dividend 8% This Year While Yum Brands Raised Its Payout Less Than 6%',
    'Mastercard raises its dividend yield forecast for 2027',
])
def test_preserve_distinct_news_and_analysis(news, title):
    assert public_noise_reason(story(title)) is None


def test_no_invented_recency_in_retained_comparison(news):
    row = story('Mastercard raised its dividend on December 1, 2026, but Visa is growing its payout faster')
    assert message_reason(row, HE)
    assert not message_reason(row, 'Mastercard העלתה את הדיבידנד ב-1 בדצמבר 2026 ואילו Visa מגדילה את התשלום מהר יותר')


@pytest.mark.parametrize('lead, allowed', [
    ('Mastercard Incorporated (NYSE: MA) today announced that its Board of Directors '
     'has declared a quarterly cash dividend of $1.00 per share, payable on February 9, 2027.', True),
    ('Mastercard declared a quarterly dividend of $1 on Dec. 27, 2026.', True),
    ('Mastercard declared a quarterly dividend of $1 on Dec. 1, 2026, payable today.', False),
    ('Mastercard today declared an annual dividend of $1.', False),
    ('Mastercard today raised its dividend from $1.25 to $1.', False),
    (LEAD + ' On October 27, 2026, Visa declared a quarterly dividend of $0.78.', True),
    (LEAD + ' ' + OLD, False),
    (LEAD + ' Mastercard declared its dividend last month.', False),
    (LEAD + ' Mastercard increased its dividend to $1 in October.', False),
    ('Mastercard today announced that it raised its dividend on December 1, 2026.', False),
    ('Mastercard raised its dividend in October. Today Visa declared a dividend.', False),
])
def test_declaration_evidence(news, lead, allowed):
    row = story(lead=lead)
    assert (public_noise_reason(row) is None) == allowed


def test_current_article_can_compare_explicitly_dated_events(news):
    title = 'Mastercard raised its dividend on December 1, 2026, but Visa is growing its payout faster'
    assert not public_noise_reason(story(title, OLD))
    assert public_noise_reason(story(title, LEAD))
    assert public_noise_reason(story(TITLE.replace('Just Raised', 'Raises'), OLD))


@pytest.mark.parametrize('punctuation', [', payable February 9.', '.', '; record date January 8.', ' per share.'])
@pytest.mark.parametrize('amount, allowed', [('$0.87', False), ('$1.00', True), ('$1,000', False), ('$1,25', False)])
def test_declaration_amount(news, punctuation, amount, allowed):
    lead = f'Mastercard today declared a quarterly dividend of {amount}{punctuation}'
    assert (public_noise_reason(story(lead=lead)) is None) == allowed


@pytest.mark.parametrize('terms', [
    'from {prior} to $1', 'to $1 from {prior}', 'to $1, from {prior}',
    'from {prior} per share to $1 per share', 'to $1 per share from {prior} per share',
])
@pytest.mark.parametrize('action, prior, allowed', [
    ('raised', '$0.87', True), ('raised', '$1.25', False), ('raised', '$1.00', False),
    ('cut', '$1.25', True), ('cut', '$0.87', False), ('cut', '$1', False),
])
def test_amount_order(news, terms, action, prior, allowed):
    title = TITLE.replace('Raised', action)
    lead = f'Mastercard today {action} its quarterly dividend {terms.format(prior=prior)}, payable February 9.'
    assert (public_noise_reason(story(title, lead)) is None) == allowed


@pytest.mark.parametrize('terms, allowed', [
    ('of $1, up from $0.87', True), ('of $1, down from $1.25', False),
    ('of $1, up from $1.25', False), ('to $1 from $0.87 on December 1, 2026', False),
])
def test_declaration_comparison(news, terms, allowed):
    lead = f'Mastercard today declared a quarterly dividend {terms}.'
    assert (public_noise_reason(story(lead=lead)) is None) == allowed


@pytest.mark.parametrize('terms, allowed', [
    ('to $1 from $1.25', False), ('from $1.25 to $1', False),
    ('to $1 from $0.87', True), ('from $.87 to $1.00', True),
    ('to $1,25', False), ('to $1,000 from $900', True),
])
def test_headline_amount_roles(news, terms, allowed):
    row = story(f'Mastercard raises its quarterly dividend {terms}, payable in February')
    assert (public_noise_reason(row) is None) == allowed


def test_unchanged_pair_cannot_confirm_raise(news):
    row = story(lead='Mastercard today declared a quarterly dividend of $1 from $1.')
    assert public_noise_reason(row)


PAIR = TITLE.replace('to $1', 'from $0.87 to $1')


@pytest.mark.parametrize('title, terms, allowed', [
    (TITLE, 'of 87 cents per share, payable February 9', False),
    (TITLE, 'of 100 cents per share, payable February 9', True),
    (PAIR, 'from $0.50 to $1', False),
    (PAIR, 'from 87 cents to $1', True),
    (PAIR, 'to 100 cents from 50 cents', False),
    (PAIR, 'to 100 cents from 87 cents', True),
])
def test_dividend_units_in_queue(news, isolated, title, terms, allowed):
    lead = f'Mastercard today declared a quarterly dividend {terms}.'
    text = HE if title == TITLE else HE.replace('ל-1 דולר', 'מ-0.87 דולר ל-1 דולר')
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), story(title, lead), 'stock-news:1:v1',
                                  'stock_news', text, NOW, title=text, tickers=('MA',))) == allowed


@pytest.mark.parametrize('prior, same', [
    ('87 cents', True), ('87¢', True), ('USD 0.87', True), ('87 US cents', True),
    ('86.5 cents', False), ('50¢', False), ('€0.87', False), ('CAD 0.87', False),
])
@pytest.mark.parametrize('order', ['from {} to $1', 'to 100 cents from {}'])
def test_prior_currency_and_order(news, prior, same, order):
    lead = 'Mastercard today raised its quarterly dividend ' + order.format(prior) + '.'
    assert (public_noise_reason(story(PAIR, lead)) is None) == same


@pytest.mark.parametrize('terms, allowed', [
    ('by 13 cents to $1', True), ('by 13 cents to 87 cents', False),
    ('by 13 cents from $0.87 to $1', True), ('by 12 cents from $0.87 to $1', False),
    ('by 15 percent to 87 cents', False), ('by 15 percent to $1', True),
    ('by 15% to 100 cents', True), ('by 15% to 87 cents', False),
    ('to USD 1.00', True), ('to 1 dollar', True), ('to 1.00 USD', True),
    ('to $1.00 CAD', False), ('to C$1', False), ('to €1', False),
    ('to 100 euro cents', False), ('to 100¢ on December 1, 2026', False),
    ('to 100 cents from $1.25', False), ('to 100 cents from 100 cents', False),
    ('to 100 cents from 87 cents per share, payable in January', True),
])
def test_units_and_context(news, terms, allowed):
    lead = f'Mastercard today raised its quarterly dividend {terms}.'
    assert (public_noise_reason(story(lead=lead)) is None) == allowed


def test_prior_evidence_is_scoped(news):
    lead = 'Mastercard today raised its quarterly dividend from 87 cents to $1.'
    peer = ' Visa today raised its dividend from 50 cents to 78 cents.'
    assert not public_noise_reason(story(PAIR, lead + peer))
    assert public_noise_reason(story(PAIR, lead.replace('quarterly', 'annual')))
    assert public_noise_reason(story(lead=lead, source_excerpt=lead.replace('87 cents', '50 cents')))
    assert not public_noise_reason(story(PAIR, 'Mastercard today raised its quarterly dividend to $1.'))
    assert public_noise_reason(story(PAIR.replace('$0.87', '50 cents'), lead))


@pytest.mark.parametrize('comparison, allowed', [
    ('an increase from $0.50', False), ('an increase from $0.87', True),
    ('a decrease from $0.87', False), ('previously 50 cents', False),
    ('up from the previous dividend of 87 cents', True),
])
def test_nominal_prior_in_queue(news, isolated, comparison, allowed):
    lead = f'Mastercard today declared a quarterly dividend of $1 per share, {comparison} per share.'
    text = HE.replace('ל-1 דולר', 'מ-0.87 דולר ל-1 דולר')
    with isolated() as conn:
        assert bool(queue_or_send(conn.cursor(), story(PAIR, lead), 'stock-news:1:v1',
                                  'stock_news', text, NOW, title=text, tickers=('MA',))) == allowed


@pytest.mark.parametrize('phrase', [
    'from', 'up from', 'an increase from', 'a rise from', 'a hike from',
    'previously', 'previous dividend of', 'from the previous',
    'an increase over the prior quarterly dividend of',
])
@pytest.mark.parametrize('prior, allowed', [('87 cents', True), ('$0.50', False)])
def test_equivalent_prior_roles(news, phrase, prior, allowed):
    lead = f'Mastercard today declared a quarterly dividend of $1, {phrase} {prior}.'
    assert (public_noise_reason(story(PAIR, lead)) is None) == allowed


@pytest.mark.parametrize('phrase, allowed', [
    ('down from', True), ('a decrease from', True), ('a reduction from', True),
    ('a cut from', True), ('an increase from', False), ('up from', False),
])
def test_nominal_direction_and_headline(news, phrase, allowed):
    title = f'Mastercard today declared a quarterly dividend of $1, {phrase} $1.25'
    lead = 'Mastercard today cut its quarterly dividend from $1.25 to $1.'
    assert (public_noise_reason(story(title, lead)) is None) == allowed


def test_nominal_prior_scope(news):
    lead = 'Mastercard today declared a quarterly dividend of $1 per share, '
    assert public_noise_reason(story(PAIR, lead + 'an increase over 50 cents.'))
    assert public_noise_reason(story(PAIR, lead + 'an increase from the prior annual dividend of 87 cents.'))
    assert not public_noise_reason(story(PAIR, lead + 'over $1 billion in total payments.'))
    assert not public_noise_reason(story(PAIR, lead + 'an increase from the previous quarterly rate of 87 cents.'))
