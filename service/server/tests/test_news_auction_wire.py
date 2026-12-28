import json
from unittest.mock import Mock

import pytest
import news_quality as q
import scanner_engine
from news_hourly_digest import _route
from test_news_single_pass import public


MULTI = """US 2-YEAR NOTE HIGH YIELD ACTUAL 4.864% (FORECAST -, PREVIOUS 4.700%) $MACRO
US 6-MONTH BILL HIGH YIELD ACTUAL 4.51% (FORECAST -, PREVIOUS 4.500%) $MACRO
US 6-MONTH BILL BID-TO-COVER ACTUAL 3.02 (FORECAST -, PREVIOUS 2.690) $MACRO|FJ"""
NOTE = 'US 2-YEAR NOTE BID-TO-COVER ACTUAL 2.47 (FORECAST -, PREVIOUS 2.650) $MACRO|FJ'


@pytest.mark.parametrize('wire,values', [
    (MULTI, ['2 שנים', '4.864%', '4.700%', '6 חודשים', '4.51%', '4.500%', '3.02', '2.690']),
    (NOTE, ['2 שנים', '2.47', '2.650']),
    (NOTE.replace('2-YEAR', '5-YEAR').replace('2.47', '2.26').replace('2.650', '2.370'),
     ['5 שנים', '2.26', '2.370']),
])
def test_auction_translation(public, monkeypatch, wire, values):
    row = dict(public, provider='telegram_channels', title=wire.splitlines()[0],
               source_facts_json=json.dumps({'source_excerpt': wire}))
    model = Mock(side_effect=lambda *a, **kw: dict(title_he='מכרז אג', summary_he=''))
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    monkeypatch.setattr('news_macro_routing.enabled', lambda: True)
    draft = q.translate_public_news(row, explain=True)
    text = draft['title_he'] + draft['summary_he']
    assert all(v in text for v in values)
    assert 'צפי' not in text and 'ביקוש' in text and '2.47%' not in text
    assert _route(row, 'market_news', text) == 'macro_news'
    assert q._public_duplicate.call_count == 1
    model.assert_not_called()


@pytest.mark.parametrize('title', [
    NOTE.replace('US ', 'US Acme Corp '), NOTE + ' correction', NOTE.replace('2.47', '-'),
    NOTE.replace('2.47', '2.47%'), NOTE.replace('2.650', '2.650%'),
    NOTE.replace('BID-TO-COVER', 'HIGH YIELD'), NOTE.replace('YEAR', 'MONTH'),
    NOTE.replace(' $MACRO', ' AUCTION DATE 2026-02-29 $MACRO'),
])
def test_unverified_wire(title):
    from news_auction_wire import auction_copy
    assert not auction_copy(dict(title=title, source_excerpt=''))


def test_incomplete_or_conflicting_excerpt():
    from news_auction_wire import auction_copy
    for body in (NOTE.replace('2.47', '2.49'), NOTE + '\nCorrection', NOTE + '\n' + NOTE):
        assert not auction_copy(dict(title=NOTE, source_excerpt=body))


def test_corporate_auction_remains_general(public, monkeypatch):
    monkeypatch.setattr('news_macro_routing.enabled', lambda: True)
    row = dict(public, title='US Acme Corp offers $2 billion in 5-year notes at auction')
    assert _route(row, 'market_news', '') == 'market_news'


@pytest.mark.parametrize('scale,unit', [('MLN', 'מיליון'), ('BLN', 'מיליארד')])
def test_explicit_optional_evidence(public, monkeypatch, scale, unit):
    title = NOTE.replace('FORECAST -', 'FORECAST 2.55').replace(
        ' $MACRO', f' OFFERED $40 {scale} AUCTION DATE 2026-12-28 $MACRO')
    row = dict(public, title=title, provider='telegram_channels')
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError))
    text = q.translate_public_news(row, explain=True)['title_he']
    assert 'צפי 2.55' in text and f'40 {unit} דולר' in text and '2026-12-28' in text
