import json
import pytest

from news_publication_gate import decide
from news_publication_receipts import evidence, duplicate



def row(title, excerpt='', provider='yahoo_priority'):
    return dict(title=title, provider=provider, scope='universe', quality_version=4,
                published_at='2026-12-21T13:00:00Z', verified_tickers_json='["CARS","COF"]',
                source_facts_json=json.dumps({'source_excerpt': excerpt}))


@pytest.fixture(autouse=True)
def configure(monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE','news_only')
    monkeypatch.setenv('TELEGRAM_CHAT_ID','-100123')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID','21')
    monkeypatch.setenv('TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED','true')


def test_relay_footer_is_not_an_update():
    title = "JUST IN: World's largest furniture retailer IKEA confirms a cyberattack on a third-party provider exposed the personal data of customers who left online reviews."
    def proof(footer, visible):
        return evidence(row(title, title+'\n\n'+footer, 'telegram_channels'), visible, 'market_news', (), 8)
    prior = proof('@example', 'אירוע סייבר ברשת')
    assert duplicate(proof('🔴Source: WG News Terminal \n\n@WatcherGuru', 'הרשת מאשרת אירוע סייבר'), [prior])
    assert not duplicate(proof('A second supplier was affected.\n@WatcherGuru', 'גם ספק נוסף נפגע'), [prior])


@pytest.mark.parametrize('title', [
    'Update: Capital One to Acquire Cars.com for $17 a Share in All-Cash Deal',
    'Capital One to Acquire Cars.com',
    'Progressive to acquire Fetch Pet Insurance for $1.2bn',
    'Gilead Sciences Acquires Immuno-Oncology Program From Tentarix',
    'ASML reports transactions and completion of its current share buyback program',
])
def test_material(title):
    assert decide(row(title),'stock_news').disposition == 'digest'


@pytest.mark.parametrize('title', [
    'Wall Street Just Cut ASML’s Target But I’m Buying at $1,400 Because They’re Missing the 58% Upside Call Still Buried Inside',
    'Steve Liesman Says Long-Term Investors Want FedEx Over UPS. UPS Pays Retirees 5.9% and Hasn’t Raised Since Early 2025',
    'eBay Billionaire Jeff Skoll’s Firm Cut 9.8 Million Shares of One Stock That Still Makes Up 95% of Its Stock Portfolio',
    'One Stock I Would Buy After Its 40% Drop',
])
def test_opinion_or_unidentified_holding(title):
    assert decide(row(title),'stock_news').disposition == 'hold'


def test_deal_receipt_keeps_new_terms():
    def proof(title):
        return evidence(row(title), title, 'market_news', (), 8)
    prior = proof('Capital One to buy Cars.com for $993M')
    assert prior
    assert duplicate(proof('Capital One Financial to Buy Cars.com in $993 Million Deal'), [prior])
    assert duplicate(proof('Capital One to acquire Cars.com'), [prior])
    for change in ['for $994M', 'for €993M', 'for $17 a share', 'for $993M in cash']:
        assert not duplicate(proof('Capital One to buy Cars.com '+change), [prior])
    assert not duplicate(proof('Capital One completes acquisition of Cars.com for $993M'), [prior])


@pytest.mark.parametrize('title', [
    'Acme May Acquire Example for $100M', 'Acme Expected to Buy Example for $100M',
    'Why You Should Buy Example for $10', 'Broker Raises Example Target to $99',
    'Acme Plans to Acquire Example', 'Acme Considers a Share Buyback Program',
    'Acme announces a new buyback program', 'Acme cancels its buyback program',
])
def test_no_unconfirmed_admission(title):
    from news_event_selection import acquisition, buyback_issuer
    assert not acquisition(title)
    assert not buyback_issuer(title)


def test_affiliation_not_a_holding():
    from news_pipeline import _notification_subject
    article = row("Example Billionaire John Doe’s Firm Cut 2 Million Shares of Widget")
    assert not _notification_subject(article, 'EXM', 'Example Inc', allow_question=True)
    assert _notification_subject(article, 'WID', 'Widget Inc', allow_question=True)
    assert _notification_subject(row('Example Inc reports sales'), 'EXM', 'Example Inc', allow_question=True)
