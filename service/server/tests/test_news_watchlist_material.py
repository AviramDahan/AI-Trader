"""Editorial decisions use original source headlines, without model calls."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from news_only_editorial import watchlist_parts
from news_watchlist_editorial import decision
from news_events.yahoo_press_release import SOURCE_KIND, candidate, release_excerpt


@pytest.mark.parametrize(('title', 'excerpt'), [
    ('Serve Robotics Advances Physical AI Services with NVIDIA',
     'Serve Link has been integrated and validated on NVIDIA DRIVE AGX Thor, with production deployments with select customers planned in 2027.'),
    ('CORSAIR and NVIDIA Announce Collaboration to Deliver Enterprise XR and AI Infrastructure',
     'The collaboration centers on CORSAIR PRO FlexGrid VisionStream, a server platform validated against the NVIDIA RTX PRO Server architecture.\n'
     'The CORSAIR PRO FlexGrid VisionStream is available now.'),
])
def test_verified_wire_deployment_enriches_watchlist_only(title, excerpt):
    row = {'title': title, 'provider': 'yahoo_priority',
           'source_facts_json': json.dumps({'source_excerpt': excerpt})}
    assert decision(row, 'NVDA', 'NVIDIA Corporation')[0] == 'watchlist_material_fact_missing'
    row['source_kind'] = SOURCE_KIND
    assert decision(row, 'NVDA', 'NVIDIA Corporation')[0] is None
    assert decision(row, 'NVDA', 'NVIDIA Corporation', allow_wire_integration=False)[0]
    row['source_facts_json'] = json.dumps({'source_excerpt': excerpt.replace('validated', 'not validated')})
    assert decision(row, 'NVDA', 'NVIDIA Corporation')[0]


def test_yahoo_wire_verifies_same_release_and_only_recovers_article_paragraphs():
    title = 'Serve Robotics Advances Physical AI Services with NVIDIA'
    published = '2026-11-30T13:00:00+00:00'
    item = {'publisher': 'GlobeNewswire', 'title': title, 'age_hours': 1, 'published_at': published,
            'url': 'https://finance.yahoo.com/technology/ai/articles/serve-130000000.html?redirect=ignore'}
    key = candidate(item)
    assert key == (item['url'].split('?')[0], title, 'globenewswire', published)
    for url in ('https://finance.yahoo.com.evil.test/a.html', 'https://user@finance.yahoo.com/a.html',
                'https://finance.yahoo.com/a/../other.html', 'http://finance.yahoo.com/a.html'):
        assert candidate(dict(item, url=url)) is None
    assert candidate(dict(item, age_hours=4)) is None
    assert candidate(dict(item, publisher='Independent Blog')) is None
    meta = {'@type': 'NewsArticle', 'headline': title, 'datePublished': published,
            'author': {'name': 'Serve Robotics Inc.'}, 'provider': {'name': 'GlobeNewswire'}}
    paragraph = 'The integration was validated on NVIDIA DRIVE and is available now for developers.'
    page = f'<script type="application/ld+json">{json.dumps(meta)}</script><div data-testid="article-body"><div><p>{paragraph}</p></div></div><p>Unrelated content</p>'
    assert release_excerpt(page.encode(), *key[1:]) == paragraph
    assert release_excerpt(page.encode(), title, 'business wire', published) == ''
    assert release_excerpt(page.encode(), title, 'globenewswire', '2026-11-30T13:02:00Z') == ''


def classify(title, ticker='NVDA', company='NVIDIA Corporation'):
    return decision({'title': title}, ticker, company)


@pytest.mark.parametrize(('left', 'right'), [
    ('Micron raises FY2027 revenue outlook to $30 billion',
     'Micron lifts FY2027 sales guidance to $30bn'),
    ('U.S. Commerce Department imposes export restrictions on Nvidia H200 chips to China',
     'BIS imposes export curbs on Nvidia H200 chips to China'),
    ('Google agrees to buy Wiz for $32 billion', 'Google signs deal to acquire Wiz for $32bn'),
])
def test_equivalent_named_events(left, right):
    ticker, company = (
        ('MU', 'Micron Technology Inc.') if left.startswith('Micron') else
        ('GOOGL', 'Alphabet Inc.') if left.startswith('Google') else ('NVDA', 'NVIDIA Corporation'))
    reason, event = classify(left, ticker, company)
    assert reason is None and event
    assert classify(right, ticker, company) == (None, event)


@pytest.mark.parametrize(('first', 'update'), [
    ('Micron raises FY2027 revenue outlook to $30 billion',
     'Micron raises FY2027 revenue outlook to $35 billion'),
    ('Micron raises FY2027 revenue outlook to $30 billion',
     'Micron raises Q1 FY2027 revenue outlook to $30 billion'),
    ('U.S. imposes export restrictions on Nvidia H200 chips to China',
     'U.S. imposes export restrictions on Nvidia H20 chips to China'),
    ('U.S. imposes export restrictions on Nvidia H200 chips to China',
     'U.S. lifts export restrictions on Nvidia H200 chips to China'),
    ('U.S. imposes export restrictions on Nvidia H200 chips to China',
     'U.S. imposes export restrictions on Nvidia H200 chips to China, with a new exception'),
    ('Google agrees to buy Wiz for $32 billion', 'Google completes its acquisition of Wiz for $32 billion'),
])
def test_new_fact_is_distinct(first, update):
    ticker, company = (
        ('MU', 'Micron Technology Inc.') if first.startswith('Micron') else
        ('GOOGL', 'Alphabet Inc.') if first.startswith('Google') else ('NVDA', 'NVIDIA Corporation'))
    initial = classify(first, ticker, company)[1]
    reason, later = classify(update, ticker, company)
    assert initial and reason is None
    assert initial != later


def test_public_watchlist_excludes_context_mentions_but_keeps_actual_partner():
    from news_watchlist_editorial import public_watchlist_subject

    incidental = {'title': 'Qualcomm jumps as chip stocks rally on Nvidia news'}
    contract = {'title': 'Nvidia and Micron sign new supply agreements with Intel'}
    assert public_watchlist_subject(incidental, 'NVDA', 'NVIDIA Corporation')[0] is False
    assert public_watchlist_subject(contract, 'NVDA', 'NVIDIA Corporation')[0] is True


def test_watchlist_related_customer_action_and_irrelevant_reactions():
    assert classify("Amazon shares jump after it orders Nvidia GPUs for new data centers")[0] is None
    assert classify("Qualcomm jumps as chip stocks rally on Nvidia news")[0] == 'watchlist_incidental_subject'
    assert classify("Asia chipmaking stocks soar tracking Nvidia rally")[0] == 'watchlist_incidental_subject'
    assert classify("Goldman says Huang return positive for Nvidia and broader AI ecosystem")[0] == 'watchlist_commentary'
    assert classify("Google signs a multiyear data-center supply contract", 'GOOGL', 'Alphabet Inc.')[0] is None
    assert classify("JUST IN: Jensen Huang admitted to additional affairs during talks with Nvidia board")[0] == 'watchlist_commentary'
    assert classify("U.S. may impose export restrictions on Nvidia H200 chips to China")[1] is None


def test_short_watchlist_message_preserves_extra_facts():
    assert watchlist_parts('MU', 'מיקרון העלתה תחזית',
                           'מיקרון העלתה תחזית\nהתחזית החדשה היא 30 מיליארד דולר.',
                           headline_only=False) == [
        'MU · מיקרון העלתה תחזית', 'התחזית החדשה היא 30 מיליארד דולר.']


def test_vetted_source_excerpt_preserves_new_terms():
    row = {'title': 'U.S. imposes export restrictions on Nvidia H200 chips to China'}
    baseline = decision(row, 'NVDA', 'NVIDIA Corporation')[1]
    row['source_facts_json'] = json.dumps({'source_excerpt': 'The new exception applies to confirmed preorders.'})
    assert baseline
    assert decision(row, 'NVDA', 'NVIDIA Corporation') == (None, None)


def test_company_investment_retained_when_first_clause_is_commentary():
    assert classify("Coherent is the real winner of the rally. Nvidia paid $2 billion for its stock")[0] is None

@pytest.mark.parametrize('title', [
    'Nvidia Stocks Slip 1.66% as S&P Weighs Downgrade Over Key-Man Risk',
    'Nvidia Stock Wavers On Headline Risks From Huang Testimony, Asia Sales',
    'Nvidia, Anthropic end sharply lower as AI selloff resumes',
    'Nvidia signs a supply contract',
])
def test_watchlist_requires_more_than_a_move_or_an_unquantified_announcement(title):
    assert classify(title)[0]


@pytest.mark.parametrize('title', [
    'Dell Faces AI Server Shipment Halt as Nvidia Tightens Asia Restrictions',
    'Nvidia, CoreWeave Face New U.S. Restrictions on China AI Chip Access',
    'Nvidia signs a multiyear cloud services contract',
    'Nvidia cuts FY2027 revenue forecast to $30 billion',
])
def test_watchlist_keeps_material_company_developments(title):
    assert classify(title)[0] is None


@pytest.mark.parametrize(('title', 'allowed'), [
    ('Brent Crude futures settle at $95.44/bbl, down $1.13, 1.17%.', False),
    ('International Court of Justice rules Myanmar committed genocide against the Rohingya people', False),
    ('US NY Fed GDP Nowcast Q4: 2.99% (prev 2.85%)', False),
    ('US CPI forecast 2.9% for next month', False),
    ('Stock futures could soar if Fed cuts interest rates', False),
    ('Federal Reserve announces schedule for interest rate discussion', False),
    ('BoC governor says inflation may not be as high as 3.5%', False),
    ('US CPI Actual 2.9% (forecast 2.8%, previous 2.7%)', True),
    ('ECB cuts interest rates by 25 basis points', True),
    ('U.S. imposes new tariffs on imported steel', True),
    ('The Strait of Hormuz closes to commercial shipping', True),
])
def test_general_topic_requires_a_broad_confirmed_development(title, allowed):
    from news_topic_materiality import market_has_material_fact

    assert market_has_material_fact(title, '') is allowed

@pytest.mark.parametrize('title', [
    'Nasdaq cuts losses after Fed cuts interest rates by 25 basis points',
    'Brent crude futures settle higher after the Strait of Hormuz closes to commercial shipping',
])
def test_market_reaction_does_not_hide_confirmed_development(title):
    from news_topic_materiality import market_has_material_fact

    assert market_has_material_fact(title, '')


@pytest.mark.parametrize(('title', 'ticker', 'company'), [
    ('Micron shares jump after Micron reports Q2 revenue of $9 billion',
     'MU', 'Micron Technology'),
    ('Novo Nordisk Phase 3 trial meets its primary endpoint', 'NVO', 'Novo Nordisk'),
])
def test_watchlist_keeps_confirmed_results_and_trial_endpoints(title, ticker, company):
    assert classify(title, ticker, company)[0] is None


def test_trial_expectation_is_not_an_outcome():
    assert classify('Novo Nordisk expects its Phase 3 trial to meet its primary endpoint',
                    'NVO', 'Novo Nordisk')[0]

@pytest.mark.parametrize(('title','allowed'), [
    ('USTR proposes new tariffs on 14 trading partners', True),
    ('USTR proposes new tariffs', False),
    ('US could announce tariffs today', False),
    ('UKMTO: Tanker struck while transiting Hormuz eastbound Nov. 22nd', True),
    ('Rumor: a tanker was struck in Hormuz', False),
    ('France officially enters a technical recession', False),
    ('France GDP contracts for a second consecutive quarter', True),
])
def test_recent_general_news_replay_keeps_attributed_events_and_requires_recession_evidence(title, allowed):
    from news_topic_materiality import market_has_material_fact

    assert market_has_material_fact(title, '') is allowed


@pytest.mark.parametrize(('title', 'allowed'), [
    ("JUST IN: 🇮🇳 India's economy grows 7.9% in Q3 2026, remaining the world's fastest-growing major economy.", True),
    ('DALLAS FED MFG. BUS. INDEX ACTUAL 6.80 (FORECAST 10.5, PREVIOUS 13.40) $MACRO|FJ', True),
    ("India's economy could grow 7.9% in Q3 2026", False),
    ("India's economy grows 7.9% in Q3 2026 if the optimistic scenario materializes", False),
    ("An analyst forecasts India's economy grows 7.9% in Q3 2026", False),
    ('DALLAS FED MFG. BUS. INDEX FORECAST 10.5 (PREVIOUS 13.40) $MACRO|FJ', False),
    ('Saudi Minister Says OPEC May Delay Decision Beyond June If Uncertainty Remains - CNBC', False),
])
def test_actual_macro_releases_are_admissible_without_promoting_forecasts(title, allowed):
    from news_topic_materiality import market_has_material_fact

    assert market_has_material_fact(title, '') is allowed


def test_title_case_acquisition_and_confirmed_oversight():
    assert classify('CRH Agrees to Acquire Karreman Quarries in Australia', 'CRH', 'CRH plc')[0] is None
    assert classify('The US House Intel Committee has been dropped from the Jensen Huang hearing - Politico. $NVDA|FJ')[0] is None
    assert classify('The US House Intel Committee may be dropped from the Jensen Huang hearing - Politico. $NVDA|FJ')[0]
    assert classify("Nvidia's CEO Huang to still testify to the leaders of the House Committees - Politico. $NVDA|FJ")[0]


@pytest.mark.parametrize(('title', 'allowed'), [
    ("Kenya's economy expanded 4.2% in the second quarter", True),
    ('Peru GDP contracted by 0.6% in Q4 2026', True),
    ('Finland GDP grows 0.7% in Q1 2026', True),
    ('Philadelphia Federal Reserve manufacturing activity survey actual -3.1 (forecast 2.0, previous 1.2)', True),
    ('South Korea manufacturing PMI final actual 51.1 (estimate 50.9; prev 50.6)', True),
    ('Vietnam industrial production actual 7.5% (forecast 7.0%, previous 7.1%)', True),
    ("Kenya's economy expanded 4.2% in Q2 in an optimistic forecast scenario", False),
    ("Acme's economy grows 15% in the second quarter", False),
    ('Philadelphia Fed manufacturing activity survey forecast -3.1 (previous 1.2)', False),
    ('Bank of Acme manufacturing activity survey actual -3.1 (forecast 2.0, previous 1.2)', False),
])
def test_new_activity_rule_generalizes_across_economies_and_formal_release_formats(title, allowed):
    from news_events.macro_rules import reported_activity_release

    assert reported_activity_release(title) is allowed


@pytest.mark.parametrize(('title', 'ticker', 'company', 'allowed'), [
    ('Senate Banking Committee withdraws from the Wells Fargo oversight hearing - MarketWatch', 'WFC', 'Wells Fargo', True),
    ('European Parliament Trade Committee joined the Apple competition hearing', 'AAPL', 'Apple Inc.', True),
    ('Australian Parliament Industry Committee was removed from the Microsoft inquiry hearing', 'MSFT', 'Microsoft Corp.', True),
    ('Micron Technology Completes Its Acquisition of Example Systems', 'MU', 'Micron Technology', True),
    ('Senate Banking Committee may withdraw from the Wells Fargo oversight hearing', 'WFC', 'Wells Fargo', False),
    ('Board Audit Committee was removed from the Apple oversight hearing', 'AAPL', 'Apple Inc.', False),
    ('Senate Banking Committee withdraws from the Citigroup oversight hearing - Wells Fargo reacts', 'WFC', 'Wells Fargo', False),
])
def test_company_rules_generalize_without_matching_an_incidental_issuer(title, ticker, company, allowed):
    assert (classify(title, ticker, company)[0] is None) is allowed

def test_active_and_passive_oversight_updates_share_the_same_event():
    active = classify('Senate Banking Committee withdraws from the Wells Fargo oversight hearing', 'WFC', 'Wells Fargo')
    passive = classify('Senate Banking Committee was removed from the Wells Fargo oversight hearing', 'WFC', 'Wells Fargo')
    assert active[0] is None and active == passive


def test_acquisition_identity_preserves_target_across_headline_styles():
    standard = classify('Acme agrees to acquire Bank of Example in Canada', 'ACME', 'Acme Inc.')
    uppercase = classify('ACME AGREES TO ACQUIRE BANK OF EXAMPLE IN CANADA', 'ACME', 'Acme Inc.')
    assert standard[0] is None and standard == uppercase


@pytest.mark.parametrize(('title', 'allowed'), [
    ('NY Fed Accepts $16.918 Bln Of $16.918 Bln Submitted To SRF', True),
    ('Federal Reserve accepts $3.2 billion of $4 billion submitted to Standing Repo Facility', True),
    ('Bank of Canada accepted C$2.5 billion of C$3 billion submitted to the overnight repo operation', True),
    ('19 Counterparties Takes $242 Mln At Fed Reverse Repo (prev $350 Mln, 1 Bid)', True),
    ('NY Fed May Accept $16.918 Bln Of $16.918 Bln Submitted To SRF', False),
    ('NY Fed Opens SRF Window With A Maximum Size Of $100 Billion', False),
    ('Example Capital Accepts $4 Billion Of $4 Billion Submitted To Repo Facility', False),
    ('US Crude Oil Futures Settle At $82.40/Bbl, Down 68 Cents, 0.82 Pct', False),
])
def test_central_bank_operations_require_named_authority_and_actual_use(title, allowed):
    from news_topic_materiality import market_has_material_fact

    assert market_has_material_fact(title, '') is allowed


@pytest.mark.parametrize(('title', 'allowed'), [
    ('Micron Technology signs a $2 billion multi-year partnership with Atlas Systems to supply DRAM chips', True),
    ('Atlas Systems enters into a multiyear supply partnership with Micron Technology to deliver DRAM chips', True),
    ('Micron Technology signed a $2.5 billion pact with Atlas Systems to supply DRAM chips', True),
    ('Micron Technology signs a multiyear partnership with Atlas Systems to explore new opportunities', False),
    ('Micron Technology plans to sign a $2 billion partnership with Atlas Systems to supply DRAM chips', False),
    ('Micron Technology to enter a $2 billion partnership with Atlas Systems to supply DRAM chips', False),
    ('Micron Technology has not signed a multiyear partnership with Atlas Systems to supply DRAM chips', False),
    ('Micron Technology signs a $2 billion non-binding partnership with Atlas Systems to supply DRAM chips', False),
    ('Micron Technology signs a partnership with Atlas Systems to supply DRAM chips', False),
    ('Micron Technology signs a multiyear partnership with a customer to supply DRAM chips', False),
    ('Atlas Systems signs a multiyear partnership with another manufacturer to supply chips that compete with Micron', False),
    ('Micron supplier Atlas Systems signs a multiyear partnership with Vector to supply DRAM chips', False),
    ('Micron Technology (MU) Is Part Of New Long Term DRAM Supply Talks', False),
    ('Corsair & NVIDIA report pact to deliver enterprise XR & AI.|FJ', False),
])
def test_watchlist_requires_a_signed_and_specific_supply_partnership(title, allowed):
    ticker, company = ('NVDA', 'NVIDIA Corporation') if title.startswith('Corsair') else ('MU', 'Micron Technology Inc.')
    assert (classify(title, ticker, company)[0] is None) is allowed
