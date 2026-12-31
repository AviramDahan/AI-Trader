"""No network or model. All source variations and stamps below are fixtures."""
import json
import pytest
from unittest.mock import Mock
from news_publication_receipts import evidence, duplicate
from news_hourly_digest import queue_or_send
from news_macro_routing import regional_pmi
from news_report_routing import is_company_report
from news_public_noise import public_noise_reason
from news_quality import translate_public_news
from news_target_pairs import conflicting_prior, target
from test_news_single_pass import public
from test_sec_public_editorial import isolated
from test_event_shadow import item, run
from shadow_context import context_evidence

PARTNERS = 'Orbit and Cedar expand cloud hosting partnership to Madrid'
SALE = 'Canada to sell $31 bln 2-Year notes on September 4, to settle on September 8'
FUND = 'US money-market fund assets down $23.4b for week ended Sep. 2 - Research'
PMI = 'US CHICAGO PMI ACTUAL 53.9 (FORECAST 56, PREVIOUS 57.4) $MACRO|FJ'
NOTE = 'Rosenblatt Adjusts Price Target on eBay to $125 From $137, Maintains Buy Rating'
OTHER = 'Rosenblatt Adjusts Price Target on eBay to $125 From $132'
STAMP = '2026-09-02T10:00:00Z'


@pytest.mark.parametrize('title', [PARTNERS, SALE, FUND,
    'State court halts Cedar equity derivatives',
    'Orbit discloses attackers accessed user data during a cyberattack'])
def test_attributed_context(title):
    first = item('a', title, 'https://example.test/a')
    assert context_evidence(first.sample)
    picks, _ = run(first, item('b', 'JUST IN: '+title+'.', 'https://example.test/b'))
    assert len(picks) == 1
    assert not run(first, receipts=picks)[0]


@pytest.mark.parametrize('bad', [PARTNERS+'?', PARTNERS.replace('Cedar', 'Orbit'),
    PARTNERS.replace('expand','might expand'), SALE.replace('September 8','September 2'),
    SALE.replace('September 4','August 31'), FUND.replace('Sep. 2','Jul. 23'),
    FUND.replace('Sep. 2','Nov. 23'), FUND.replace('Sep. 2','Sep. 31')])
def test_abstain(bad):
    assert not context_evidence(item('x', bad).sample)


def test_substantive_context_and_source():
    for tail in ('The issuer denies this.', 'But the expansion was delayed.\nhttps://example.test/a'):
        assert not run(item('x', PARTNERS, tail))[0]
    assert not run(item('x', PARTNERS, provider='yahoo_priority'))[0]
    assert not run(item('x', PARTNERS, observed_reason='contradiction'))[0]


@pytest.mark.parametrize('bad', ['Cedar Corp','Loans Bank','Growth Fund','Pacific Inc'])
def test_company_named_index(bad):
    assert not regional_pmi(PMI.replace('CHICAGO',bad))


def test_different_consensus_same_print(monkeypatch):
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-100123')
    monkeypatch.setenv('TELEGRAM_MACRO_NEWS_THREAD_ID', '212')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '211')
    def receipt(title, topic):
        return evidence(dict(title=title, published_at=STAMP, provider='telegram_channels'),
                        title, topic, (), 'test')
    prior = receipt(PMI, 'market_news')
    assert prior
    assert duplicate(receipt(PMI.replace('56,','56.4,'), 'macro_news'), [prior])
    assert duplicate(receipt('BREAKING: '+PMI.replace('56,','56.4,'), 'macro_news'), [prior])
    for changed in ('53.8','54.0'):
        assert not duplicate(receipt(PMI.replace('53.9', changed), 'macro_news'), [prior])
    assert not duplicate(receipt(PMI.replace('CHICAGO','NEW YORK'), 'macro_news'), [prior])


@pytest.mark.parametrize('title,tokens', [
    ('Tesla Faces Potential Recall of 3.7 Million Vehicles', ('עשויה','קריאה לתיקון','3.7 מיליון')),
    ('Orion Faces Possible Recall of 42 Thousand Vehicles', ('עשויה','קריאה לתיקון','42 אלף')),
    ('Healthpeak Properties (DOC) Stock Looks Below Fair Value As Shares Rose 37%', ('הערכת','עלתה','37%','לא צוינה')),
    ('Lululemon (LULU) Stock Still Trades At A Discount As Shares Fell 81%', ('הערכת','ירדה','81%','לא צוינה')),
    ('Zoetis to Host Webcast and Conference Call on Fourth Quarter and Full Year 2026 Financial Results',
     ('תקיים','הרביעי','2026','לשנה כולה')),
    ('SK Hynix to buy $6.9 billion of ASML DUV scanners through 2028', ('צפויה','סורקי','6.9','דולר','2028'))])
def test_original_only(public, monkeypatch, title, tokens):
    import scanner_engine
    monkeypatch.setattr(scanner_engine, '_ollama_json', Mock(side_effect=AssertionError))
    result = translate_public_news(dict(public, title=title, publisher='Market Bulletin',
                                        provider='yahoo_priority', scope='universe'), explain=True)
    assert all(t in result.get('title_he','') for t in tokens), result
    assert not is_company_report(title)


def test_no_guessed_metric():
    title = "After Mizuho's Cut, Lam Research Stock Has a $1 Billion Gap to Fill"
    assert public_noise_reason(dict(title=title)) == 'public_news_unspecified_gap_metric'
    assert public_noise_reason(dict(title=title,source_excerpt='A new revenue projection.')) != 'public_news_unspecified_gap_metric'


@pytest.mark.parametrize('peer,conflict', [(OTHER,True), (OTHER.replace('132','137'),False),
    (OTHER.replace('125','124'),False), (OTHER.replace('132','110'),False),
    (OTHER.replace('Rosenblatt','Citi'),False), (OTHER.replace('$','€'),False)])
def test_conflict(isolated,peer,conflict):
    from datetime import datetime,timezone
    with isolated() as conn:
        cur=conn.cursor()
        for i,title in enumerate((NOTE,peer)):
            cur.execute("INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,"
                        "provider,content_hash,analysis_status,verified_tickers_json) VALUES(?,'universe',?,"
                        "'News','https://example.test/',?,?,'yahoo_priority',?,'public_translated',?)",
                        (str(i),title,STAMP,STAMP,str(i)*20,json.dumps(['EBAY'])))
        for record in conn.execute('SELECT * FROM scanner_news').fetchall():
            row = dict(record)
            assert conflicting_prior(cur,row) is conflict
            if conflict:
                assert not queue_or_send(cur,row,'key','stock_news','fixture',datetime.now(timezone.utc),
                                         title='fixture',tickers=['EBAY'])
                assert not conn.execute('SELECT 1 FROM scanner_telegram_outbox').fetchone()
            assert not conflicting_prior(cur,dict(row,fetched_at='2026-09-03T11:00:00Z'))


@pytest.mark.parametrize('old,new',[(335,340),(60,57),(410,380),(210,180),(74,72),(210,200),
                                     (60,55),(19,18),(230,210),(32,29),(95,90),(360,275)])
def test_distinct_updates(old,new):
    title = f'Citi Adjusts Price Target on Cedar to $' + str(new) + ' From $' + str(old) + ', Maintains Outperform Rating'
    record = target(dict(title=title,published_at=STAMP,fetched_at=STAMP),include_rating=True)
    assert record and record.up == (new > old) and record.amounts[1:]==(old,new)


def test_weekly_equivalent_units_and_revisions():
    def observation(k, text):
        return item(k, text, release='weekly')
    a = observation('a', FUND)
    b = observation('b', FUND.replace('money-market', 'money market').replace('23.4b','23400 million')
                    .replace('for week','for the week').replace('Sep.','September'))
    assert len(run(a,b)[0]) == 1
    for old, new in [('23.4','23.5'), ('Research','Statistics'), ('down','up')]:
        assert len(run(a,observation('c', FUND.replace(old,new)))[0]) == 2


def test_call_with_real_financial_values():
    assert is_company_report('Cedar reports Q3 financial results: revenue $50 million, EPS $1.50; to host webcast')


@pytest.mark.parametrize('market', ['NYMEX Nat Gas January futures settle at $3.0800/MMBtu',
    'COMEX copper Feb. futures settle at $4.01/lb', 'NYMEX diesel Sep futures settle at $2.14/gal'])
def test_contract_unit_invariance(market):
    original = item('a',market)
    assert not run(original)[0]
    result, _ = run(original, compare_unit_forms=True)
    assert len(result) == 1
    assert next(iter(result.values()))['evidence']['price'][2] == market
    other = item('b', market.replace('/', ' per '))
    assert len(run(original,other, compare_unit_forms=True)[0]) == 1
    assert not run(original,other, compare_unit_forms=True,receipts=result)[0]
    for bad in (item('a',market,'Incomplete.'),item('a',market,observed_reason='source_conflict'),
                item('a',market,provider='example'),item('a',market.replace('settle','trade')),
                item('a',market.split('/')[0]+'/troy oz')):
        assert not run(bad,compare_unit_forms=True)[0]


def test_target_not_downgrade():
    from news_analyst_presentation import analyst_headline
    text = analyst_headline('Mizuho Cuts Price Target on Lam Research to $275 From $360, Maintains Outperform Rating',
                            'wrong')
    assert 'מחיר היעד' in text and 'הדירוג נותר Outperform' in text


def test_forward_purchase_not_revenue():
    from news_claim_context import claim_copy
    title = 'Cedar to acquire €24 million of Orbit GPU servers through 2031'
    copy = claim_copy(title, '')
    assert all(t in copy for t in ('צפויה', 'שרתי', '24 מיליון אירו', '2031'))
    assert not claim_copy(title, 'The deal could be cancelled.')
    assert not claim_copy(title.replace('through', 'in'), '')


def test_digest_identity_with_echo():
    from news_hourly_digest import _story
    def story(title):
        return _story(dict(title=title, url='', published_at=STAMP,
                           source_facts_json=json.dumps(dict(title=title, source_excerpt=title))))
    a,b = story(PMI), story('BREAKING: '+PMI.replace('56,','56.4,'))
    assert a.market_identity == b.market_identity and a.market_identity
    assert not a.passages and not b.passages
    assert a.market_figures == b.market_figures
