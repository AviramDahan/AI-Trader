"""Retained headlines from 17–23 Dec 2026. No inferred event dates."""
import pytest
from test_news_stock_display import public, story
from news_analyst_presentation import analyst_change
from news_analyst_routing import is_analyst_update
from news_hourly_digest import _route

COIN = 'Cantor Fitzgerald Cut Its Coinbase Target to $133 From $200. It Still Sees 37% Upside'
CB = 'Raymond James Downgrades Chubb to Outperform From Strong Buy'


@pytest.mark.parametrize('ticker,title,key', [
    ('MSFT', 'Citi Cut Its Microsoft Target, but Still Sees 44% Upside. Here’s How', 'target_down'),
    ('MSFT', 'Citi Cuts Microsoft Stock Target to $650 but Remains Bullish', 'target_down'),
    ('MSFT', 'Citi cuts Microsoft target on near-term headwinds, says shares attractive for 2027', 'target_down'),
    ('AMAT', 'Cantor Fitzgerald Cut Its Applied Materials Target. It Still Sees 30% Upside', 'target_down'),
    ('FANG', 'Citigroup Downgrades Diamondback Energy to Neutral From Buy, Price Target $180', 'rating_down'),
    ('CB', CB, 'rating_down'),
    ('CB', CB.replace('Raymond James', 'Other Firm'), 'unclear'),
    ('CB', CB.replace('Downgrades', 'Upgrades'), 'unclear'),
    ('COIN', COIN, 'target_down'),
    ('COIN', COIN.replace(' to ', ' To '), 'target_down'),
    ('MSFT', 'Citi Cuts Microsoft PT to $400 From $430', 'target_down'),
    ('XYZ', 'Broker Raises Example Price Target to US$400 From C$350', 'unclear'),
    ('XYZ', 'Broker Cuts Example Price Target to $400 From €450', 'unclear'),
    ('XYZ', 'Broker Cuts Example Price Target to $400 From $450, Maintains Buy', 'target_down'),
])
def test_analyst_direction(ticker, title, key):
    if ticker == 'MSFT' and 'but' in title:
        from news_stock_display import display_impact
        assert display_impact(story(title, ticker), {ticker}, 'unclear') == key
    assert (analyst_change(title, ticker) or 'unclear') == key


@pytest.mark.parametrize('title', [
    'Lennar Profit Outlook Cut on Weaker 2027 Prices, Deliveries, Morgan Stanley Says',
    'General Mills profit outlook prompts Jefferies to cut forecasts',
    'Cantor Fitzgerald cuts Applied Materials price target but still sees upside potential',
    COIN,
])
def test_digest_routes(monkeypatch, title):
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED','true')
    monkeypatch.setenv('TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED','true')
    assert _route(dict(title=title, provider='scanner_yahoo'), 'stock_news', 'עדכון') == 'analyst_update'


@pytest.mark.parametrize('title', [
    'Firm Cuts Example EPS Target, But Still Sees 20% Upside',
    'Broker Raises Acme Profit Target. It Still Sees 15% Upside',
    'Broker Raises Example Stock Target to $0',
    'Broker May Cut Its Example Target. It Still Sees 30% Upside',
    'Company Cut Its Revenue Target. It Still Sees 30% Upside',
    'Example cuts profit outlook, company says',
    'Example cuts its own forecasts',
    'Analyst might cut forecasts after earnings',
    'Broker could cut Example price target but sees upside potential',
    'Broker lowers Example price target to C$500 from US$550',
    'Hospital raises physical therapy PT to $550 from $500',
])
def test_no_spurious_analyst(title):
    assert not is_analyst_update(title)


@pytest.mark.parametrize('ticker,source,broker,old,new', [
    ('GOOGN', 'Rosenblatt Securities Adjusts Price Target on Alphabet to $410 From $380', 'Rosenblatt Securities', 380, 410),
    ('NVDA', 'Evercore ISI Adjusts Nvidia Price Target to $151 From $184', 'Evercore ISI', 184, 151),
    ('NVDA', 'Tigress Financial Adjusts Price Target on Nvidia to $360 From $425, Maintains Strong Buy Rating', 'Tigress Financial', 425, 360),
    ('AKAM', 'DA Davidson Adjusts Akamai Technologies Price Target to $150 From $125', 'DA Davidson', 125, 150),
    ('COIN', COIN, 'Cantor Fitzgerald', 200, 133),
])
def test_render_source_order(monkeypatch, ticker, source, broker, old, new):
    from news_pipeline import _stock_broadcast_alert_message
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED','true')
    row = dict(story(source, ticker), title_he=f'מחיר היעד עלה מ־{new} ל־{old}')
    text = _stock_broadcast_alert_message(row)
    assert broker in text and f'מ־${old} ל־${new}' in text
    assert ('Strong Buy' in text) == ('Strong Buy' in source)
    assert ('37%' in text) == ('37%' in source)


def test_related_assets_do_not_change_subject():
    from news_hourly_digest import _impact_article, render
    import json
    symbols = ['COIN', 'CRCL', 'USDC-USD']
    n = dict(story(COIN, 'COIN'), verified_tickers_json=json.dumps(symbols), analysis_status='analyzed')
    article = _impact_article(n, dict(title='עדכון', tickers=symbols), 'analyst_update', None, None)
    text = render('hourly', None, [article], single=True)
    assert '🔴 הורדת מחיר יעד · Coinbase' in text
    assert 'CRCL' not in text and 'USDC-USD' not in text


def test_security_class_needs_source_support():
    from news_analyst_presentation import supported_symbols
    assert supported_symbols('Rosenblatt Adjusts Alphabet Price Target', ['GOOGN'], str) == []
    assert supported_symbols('Broker Adjusts Example Price Target', ['EX'], lambda _: 'Example ADR') == []
    assert supported_symbols('Broker Adjusts Example ADR Price Target', ['EX'], lambda _: 'Example ADR') == ['EX']
    assert supported_symbols('Broker Adjusts Example Price Target', ['EX'], lambda _: 'Example Preferred') == []
