import json
from unittest.mock import Mock, patch

import pytest
import news_quality as q
import scanner_engine
from news_hourly_digest import _market_headline_tickers, _route
from test_news_single_pass import public


PAIR = 'Disney Just Raised Its Dividend 33% but Comcast Still Offers Retirees a Bigger Yield'
BILL = 'US 4-Week Bill Auction'
BODY = BILL + '\nHigh Yield 4.165%\nBid-to-cover 2.89\nSells $90 bln\nAwards 81.32% of bids at high|FJ'
CUT = 'Coinbase Cuts Stablecoin Forecast By 60% — Now Higher Treasury Yields Are Vying For Investors’ Dollars'


def symbols(title, firms):
    with patch('news_pipeline._company_for_ticker', side_effect=lambda cur, t: firms[t]):
        return _market_headline_tickers(None, dict(title=title), list(firms))


def test_comparison_at_queue_and_delivery():
    firms = {'CMCSA': 'Comcast', 'DIS': 'Walt Disney Company (The)', 'ABC': 'Alpha Brands'}
    assert set(symbols(PAIR, firms)) == {'DIS', 'CMCSA'}
    assert symbols(PAIR, {'CMCSA': 'Comcast'}) == ['CMCSA']
    assert 'DIS' not in symbols(PAIR, {**firms, 'XYZ': 'Disney Realty'})
    assert 'DIS' not in symbols('Disney fans visit Comcast offices', firms)
    assert set(symbols(PAIR.replace('Disney','Orchid'), {'CMCSA':'Comcast','ORC':'Blue Orchid Inc'})) == {'ORC','CMCSA'}


@pytest.mark.parametrize('title,body,expected', [
    (BILL, BODY, ['4', '4.165%', '2.89', '90 מיליארד', '81.32%']),
    (CUT, '', ['Coinbase', '60%', 'תשואות', 'משקיעים']),
])
def test_repeated_truncation(public, monkeypatch, title, body, expected):
    row = dict(public, title=title, scope='market' if body else 'universe',
               provider='telegram_channels' if body else 'yahoo_priority',
               source_facts_json=json.dumps({'source_excerpt': body}))
    bad = dict(title_he='מכרז אג', summary_he='')
    if not body:
        bad.update(title_he='תחזית המטבעות היציבים ירדה ב-60% – תשואות גבוהות על אג', interpretation_he='')
    model = Mock(side_effect=[bad.copy(), bad.copy()])
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    monkeypatch.setattr('news_macro_routing.enabled', lambda: True)
    result = q.translate_public_news(row, explain=True)
    text = result['title_he'] + ' ' + result['summary_he']
    assert all(token in text for token in expected)
    model.assert_not_called()
    assert q._public_duplicate.call_count == 1
    assert _route(row, 'market_news', text) == ('macro_news' if body else 'market_news')


def test_other_terms_and_scales():
    from news_macro_routing import bill_auction_copy
    title = 'US 13-Week Treasury Bill Auction'
    body = BODY.replace(BILL, title).replace('bln', 'mln')
    text = bill_auction_copy(title, body)
    assert '13 שבועות' in text and '90 מיליון' in text
    assert not bill_auction_copy(BILL, body)
    assert not bill_auction_copy(title, body.replace('81.32', '110'))
    assert not bill_auction_copy(title, body + ' correction')
    assert not bill_auction_copy(title, body.replace('mln', 'bn?'))


def test_other_issuers_and_unsupported_clauses():
    other = CUT.replace('Coinbase Cuts Stablecoin', 'Acme Raises Sales').replace('60%', '3.5%')
    copy = q._treasury_copy(dict(title=other, source_excerpt=''))
    assert 'Acme העלתה' in copy and 'המכירות' in copy and '3.5%' in copy
    for title in (CUT + ' after correction', CUT.replace('By', 'To'), CUT.replace('Higher', 'Lower')):
        assert not q._treasury_copy(dict(title=title, source_excerpt=''))
    assert not q._treasury_copy(dict(title=CUT, source_excerpt='Additional material facts'))


def test_unstructured_bond_copy_retries_with_specific_feedback(public, monkeypatch):
    row = dict(public, title='US Treasury yields rise on higher demand for bonds')
    bad = dict(title_he='התשואות על אג', summary_he='')
    good = dict(title_he='תשואות איגרות החוב של ממשלת ארצות הברית עולות על רקע עלייה בביקוש', summary_he='')
    model = Mock(side_effect=[bad, good])
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    result = q.translate_public_news(row, explain=True)
    assert result['title_he'] == good['title_he']
    assert 'איגרות חוב' in model.call_args_list[1].args[1]['editor_feedback']
