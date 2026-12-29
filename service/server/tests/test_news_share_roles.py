"""Offline translation, retention and ambiguity checks for share agreements."""
from unittest.mock import Mock

import pytest

from news_public_facts import UNGROUNDED, message_reason
from news_share_roles import share_copy, share_roles
from test_news_single_pass import public


WIRE = "Gemini Space Station's Winklevoss Capital Agrees to Buy 1.18 Million Shares From Nasdaq"
GOOD = 'לפי הדיווח על Gemini Space Station, Winklevoss Capital הסכימה לרכוש 1.18 מיליון מניות מ־Nasdaq'


def test_public_agreement_and_retained_copy(public, monkeypatch):
    import news_quality as quality
    row = dict(public, provider='yahoo_priority', scope='universe', ticker='NDAQ', title=WIRE)
    model = Mock(side_effect=AssertionError('unexpected translation call'))
    monkeypatch.setattr('scanner_engine._ollama_json', model)
    result = quality.translate_public_news(row, explain=True)
    assert result['title_he'] == GOOD
    assert not result['summary_he'] and not result['interpretation_he']
    assert message_reason(row, result['title_he']) is None
    quality._public_duplicate.assert_called_once()
    for text in (
        'Winklevoss Capital של Gemini Space Station הסכימה לרכוש 1.18 מיליון מניות מ-Nasdaq',
        GOOD.replace('הסכימה לרכוש', 'רכשה'),
        GOOD.replace('מניות', 'מניות של Gemini Space Station'),
        GOOD.replace('1.18', '1.8'),
        GOOD + ' במסגרת גיוס הון',
        GOOD.replace('Winklevoss Capital', 'Nasdaq').replace('מ־Nasdaq', 'מ־Winklevoss Capital'),
    ):
        assert message_reason(row, text) == UNGROUNDED


@pytest.mark.parametrize('impact', ['true', 'false'])
@pytest.mark.parametrize('tickers', ['NDAQ', 'GEMI, NDAQ'])
def test_rendered_notice_is_accepted_without_appended_claims(public, monkeypatch, impact, tickers):
    from news_pipeline import _stock_broadcast_alert_message
    monkeypatch.setenv('TELEGRAM_STOCK_IMPACT_LABELS_ENABLED', impact)
    row = dict(public, title=WIRE, title_he=GOOD, ticker=tickers, headline_only=True)
    notice = _stock_broadcast_alert_message(row)
    assert GOOD in notice
    assert message_reason(row, notice) is None
    assert message_reason(row, notice + '\nהחברה הנפיקה מניות') == UNGROUNDED


@pytest.mark.parametrize('count,shown', [('130,000', '130,000'), ('12 thousand', '12 אלף'),
                                         ('3.5 billion', '3.5 מיליארד')])
def test_unseen_parties_and_scales(count, shown):
    title = f'Blue-River’s Delta Capital agrees to purchase {count} shares from West Bank.'
    assert share_roles(title) == ('Blue-River', 'Delta Capital', 'West Bank', shown)
    assert share_copy(title, title) == f'לפי הדיווח על Blue-River, Delta Capital הסכימה לרכוש {shown} מניות מ־West Bank'
    assert share_copy(title, 'The filing states a separate transaction date.') is None


@pytest.mark.parametrize('title', [
    'River agrees to acquire 300 shares from Hill',
    "River's Delta may agree to buy 300 shares from Hill",
    "River's Delta buys 300 shares from Hill",
    "River's Delta agrees to buy 300 shares from Hill for $8 each",
    "River's Delta agrees to buy 300 shares from Hill?",
    "River's Delta agrees to buy 300 shares from Delta",
    "River's Delta agrees to sell 300 shares to Hill",
    "River's Delta agrees to buy 300 shares on Nasdaq",
])
def test_other_transactions_retain_normal_editorial_flow(title):
    assert share_roles(title) is None
