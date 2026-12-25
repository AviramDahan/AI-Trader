import json

import pytest

from news_publication_gate import decide
from test_sec_public_editorial import isolated


def item(title, excerpt='', provider='telegram_channels', **extra):
    return {'title': title, 'provider': provider, 'source_facts_json': json.dumps({'source_excerpt': excerpt}), **extra}


@pytest.mark.parametrize('title,topic,disposition,reason', [
    ('Federal Reserve cuts rates by 25 basis points', 'market_news', 'direct', 'market_development'),
    ('USTR proposes new 15% tariffs on European imports', 'market_news', 'direct', 'formal_policy_proposal'),
    ('Congress passed a funding bill to avert a government shutdown', 'market_news', 'direct', 'sector_policy_action'),
    ('Synthetic cuts its 2026 guidance after a supplier delay', 'stock_news', 'direct', 'material_company_event'),
    ('Morgan Example raises Synthetic price target from $100 to $130', 'stock_news', 'specialist', 'verified_analyst_action'),
    ('Why could Synthetic stock double this year?', 'stock_news', 'hold', 'public_quality_opinion_or_promotion'),
    ('Synthetic shares rose 12% at the close', 'stock_news', 'hold', 'price_or_market_recap'),
    ('The agency published the new annual report on banking', 'market_news', 'hold', 'report_source_empty'),
    ('Synthetic could cut its guidance later this year', 'stock_news', 'review', 'unconfirmed_development'),
    ('Ownership notice in the specialized feed', 'ownership_activity', 'specialist', 'existing_specialist_route'),
])
def test_gate_uses_original_development(title, topic, disposition, reason):
    result = decide(item(title, interpretation_he='החברה חתמה על הסכם ענק'), topic)
    assert (result.disposition, result.reason) == (disposition, reason)
    if result.disposition == 'direct':
        assert result.evidence == title


def test_exact_report_conclusion_becomes_digest_and_actual_figures_keep_reports_topic():
    excerpt = 'The report finds that there is insufficient evidence of coordinated pricing among suppliers.'
    report = decide(item('Agency releases annual report on fuel markets', excerpt), 'market_news')
    assert (report.disposition, report.evidence) == ('digest', excerpt)
    earnings = decide(item('Synthetic reports third quarter financial results',
                           'In the third quarter, Synthetic reported revenue of $2.1 billion.'),
                      'stock_news')
    assert (earnings.disposition, earnings.topic) == ('specialist', 'company_report')


@pytest.mark.parametrize('title,disposition,reason', [
    ('Example Securities Initiates Cedar Holdings at Buy With $56 Price Target', 'specialist', 'verified_analyst_action'),
    ('Vendor Desk Cuts Nova Industries Stock to Underweight', 'specialist', 'verified_analyst_action'),
    ('Nova Systems initiates cloud upgrade at major facility', 'review', 'material_change_not_established'),
    ('Cedar Bio reports positive topline results from Phase 3 vaccine trials', 'digest', 'reported_pivotal_trial_results'),
    ('ORX Drug Meets Goals in 2 Phase III Skin Disease Studies', 'digest', 'reported_pivotal_trial_results'),
    ('Cedar Bio expects to report positive topline results from Phase 3 drug trials', 'review', 'unconfirmed_development'),
    ('Cedar Energy Texas Solar Facility Now Operational in Texas', 'digest', 'completed_commercial_operation'),
    ('North Energy plans to start commercial operations at its wind farm in June', 'review', 'material_change_not_established'),
])
def test_factual_actions_remain_distinct_from_previews(title, disposition, reason):
    result = decide(item(title, provider='yahoo_priority'), 'stock_news')
    assert (result.disposition, result.reason)==(disposition, reason)


@pytest.mark.parametrize('title,status', [
    ('Cedar Bio Expects Delay in US Novera Submission for Lymphoma Treatment', 'expected_delay'),
    ('Northstar Therapeutics Postpones FDA Filing for its New Treatment', 'reported_delay'),
    ('Northstar Therapeutics Provides Update on Regulatory Timeline', ''),
    ('Cedar Bio Could Delay US Novera Submission for Lymphoma Treatment', ''),
    ('Analysts Expect Delay in Cedar Bio US Submission for Lymphoma Treatment', ''),
    ('Cedar Bio Does Not Expect Delay in US Novera Submission for Lymphoma Treatment', ''),
])
def test_reported_regulatory_delay_preserves_status(title, status):
    result = decide(item(title, provider='yahoo_priority'), 'stock_news')
    assert (result.event_status if 'filing_delay' in result.reason else '') == status
    if status:
        assert (result.disposition, result.evidence) == ('digest', title)


def test_a_company_forecast_of_delay_cannot_be_translated_as_a_completed_delay():
    from news_quality import public_financial_terms

    original = 'Cedar Bio Expects Delay in US Novera Submission for Lymphoma Treatment'
    assert public_financial_terms('סידר ביו צופה עיכוב בהגשת הבקשה בארצות הברית', original)
    assert not public_financial_terms('סידר ביו דחתה את הגשת הבקשה בארצות הברית', original)


def test_historical_dividend_streak_with_income_teaser_is_held():
    title = ("Cedar Raised Its Dividend 35 Straight Years. Here's How Many Shares You Need "
             "for $1,000 in Yearly Passive Income.")
    result = decide(item(title, provider='yahoo_priority'), 'stock_news')
    assert (result.disposition, result.reason) == ('hold', 'public_news_investment_hypothetical')


def test_current_dividend_declaration_is_not_evergreen_teaser():
    from news_public_noise import public_noise_reason

    title = ("Cedar Declares Quarterly Dividend of $0.75. Here's How Many Shares You Need "
             "for $1,000 in Yearly Passive Income.")
    assert public_noise_reason(item(title)) is None


def test_market_digest_ticker_labels_require_original_headline_evidence(monkeypatch):
    from news_hourly_digest import _market_headline_tickers

    issuers = {'MO': 'Altria Group', 'NVDA': 'NVIDIA Corporation'}
    monkeypatch.setattr('news_pipeline._company_for_ticker', lambda _, ticker: issuers[ticker])
    row = {'title': 'Altria declares a quarterly dividend of $1.06'}
    assert _market_headline_tickers(None, row, ['MO', 'NVDA']) == ['MO']


def test_security_investigation_cannot_establish_a_broader_confirmed_incident():
    title = 'National agency suffers cyberattack'
    excerpt = ('The payments division is investigating a cybersecurity breach and took some systems offline '
               'as a precaution.')
    rejected = decide(item(title, excerpt), 'market_news')
    assert (rejected.disposition, rejected.reason) == ('review', 'security_incident_scope_or_confirmation_unclear')
    confirmed = decide(item('Synthetic confirms a data breach',
                            'The company confirmed that an attacker accessed customer records.'), 'stock_news')
    assert confirmed.disposition == 'direct'


def test_confirmed_launch_partner_and_credit_outlook_have_their_own_status():
    launch = 'Synthetic: Example is first confirmed launch partner for Synthetic Autos in UK|FJ'
    rating = "Moody's affirms Synthetic's Aa3 rating, shifts outlook to negative on Example deal"
    pilot = decide(item(launch), 'market_news')
    credit = decide(item(rating, provider='yahoo_priority'), 'stock_news')
    assert (pilot.disposition, pilot.event_status) == ('digest', 'reported_expansion')
    assert (credit.disposition, credit.event_status) == ('digest', 'reported_outlook_change')
    assert decide(item(launch.replace('confirmed', 'potential')), 'market_news').disposition != 'digest'
    held = decide(item(rating.replace('shifts outlook to negative', 'may shift outlook to negative')), 'stock_news')
    assert held.event_status != 'reported_outlook_change'


def test_repeated_survey_summary_requires_new_detail():
    title = 'Fed Beige Book: Prices increased moderately overall, as in the prior reporting period.|FJ'
    result = decide(item(title, title), 'market_news')
    assert (result.disposition, result.reason) == ('hold', 'routine_survey_repeats_prior_period')
    further_detail = 'Seven districts reported weaker hiring compared with three a month earlier.'
    assert decide(item(title, further_detail), 'market_news').reason != 'routine_survey_repeats_prior_period'


@pytest.mark.parametrize('title,reason', [
    ("Example Realty Acquires Kensington Partners' Remaining Stake in North Data",
     'automatic_review_completed_stake_acquisition'),
    ('Example Capital (EXC) Closes $6.2 Billion AI Fund With Global Growth Equity Reach',
     'automatic_review_closed_fund'),
    ('Example Labs Launches Platform for Urology in the U.S.; First Commercial Cases Completed',
     'automatic_review_delivered_commercial_launch'),
    ('Canada S&P Global Services PMI Nov: 47.7 (prev 48.1)', 'automatic_review_measured_release'),
    ('US EIA NatGas Storage Change (BCF) 27-Nov: -24 (est -21; prev -24)',
     'automatic_review_measured_release'),
])
def test_automatic_review_routes_specific_completed_events_to_digest(title, reason):
    result = decide(item(title), 'stock_news')
    assert (result.disposition, result.reason, result.evidence) == ('digest', reason, title)


@pytest.mark.parametrize('title', [
    'Example Capital Considers Closing a $6.2 Billion AI Fund',
    'Example Capital Closes $6.2 Billion AI Fund Subject to Final Approval',
    'Example Capital Closes $6.2 Billion AI Fund?',
    'Example Labs Launches New Platform; First Commercial Cases Expected',
    'Canada S&P Global Services PMI Nov: 47.7 (prev 148.1)',
    'Canada S&P Global Services PMI Nov: 47.7 (forecast 48.1)',
    'US EIA NatGas Storage Change (BCF) 27-Nov: -24 (est -21; prev -)',
])
def test_automatic_review_cannot_supply_missing_evidence(title):
    from news_publication_review import evidence

    assert evidence(title) is None
    assert not decide(item(title), 'stock_news').reason.startswith('automatic_review_')


@pytest.mark.parametrize('tail,qualifies', [
    ('to $165 From $170, Keeps Buy Rating', True),
    ('to $175 From $170, Keeps Buy Rating', False),
    ('to $170 From $170, Keeps Buy Rating', False),
    ('to €165 From $170', False),
    ('to 165 From 170', False),
])
def test_analyst_trim_requires_a_verified_target_decrease(tail, qualifies):
    verdict = decide(item('Example Analyst Trims Price Target on Synthetic ' + tail), 'stock_news')
    assert (verdict.topic == 'analyst_update') is qualifies


@pytest.mark.parametrize('title', [
    'EIA GASOLINE INVENTORIES ACTUAL 1.138M (FORECAST 2M, PREVIOUS 1.733M) $MACRO|FJ',
    'EIA CRUDE CUSHING INVENTORIES ACTUAL -0.590M (FORECAST -, PREVIOUS -0.534M) $MACRO|FJ',
    'US MBA 30-YR MORTGAGE RATE ACTUAL 7.28% (FORECAST -, PREVIOUS 7.38%) $MACRO|FJ',
    'U.S. MBA MORTGAGE APPLICATIONS ACTUAL -3.6% (FORECAST -, PREVIOUS 6.1%)',
])
def test_reported_weekly_comparison_without_body_stays_in_summary(title):
    result = decide(item(title), 'market_news')
    assert (result.disposition, result.reason, result.evidence, result.event_status) == (
        'digest', 'reported_weekly_comparison', title, 'reported')


@pytest.mark.parametrize('title', [
    'EIA Weekly Inventories',
    'EIA GASOLINE INVENTORIES FORECAST 2M (PREVIOUS 1.733M) $MACRO|FJ',
    'EIA GASOLINE INVENTORIES ACTUAL 1.138M (FORECAST 2M, PREVIOUS -) $MACRO|FJ',
    'US MBA MORTGAGE APPLICATIONS ACTUAL -3.6% (FORECAST -, PREVIOUS 6.1M)',
    'Synthetic MBA MORTGAGE APPLICATIONS ACTUAL -3.6% (FORECAST -, PREVIOUS 6.1%)',
])
def test_weekly_comparison_does_not_pretend_missing_or_unrelated_values_are_evidence(title):
    assert decide(item(title), 'market_news').reason != 'reported_weekly_comparison'


def test_weekly_fallback_does_not_delay_an_existing_market_alert():
    title = 'EIA CRUDE OIL INVENTORIES ACTUAL -1.2M (FORECAST -0.8M, PREVIOUS 0.5M)'
    assert decide(item(title), 'market_news').disposition == 'direct'


@pytest.mark.parametrize(('title','reason','status'), [
    ('Synthetic Secures $118 Million Credit Facility From Example', 'quantified_company_financing', 'reported_financing'),
    ('Synthetic Prices $281 Million Senior Notes Offering', 'quantified_company_financing', 'reported_financing'),
    ('Synthetic granted FDA Fast Track designation for locally advanced lung cancer',
     'clinical_fast_track_designation', 'reported_designation'),
    ('Synthetic to pay $13M after violating state packaging law', 'quantified_enforcement_payment', 'reported_payment'),
    ('Synthetic to lay off 28% of its staff', 'quantified_workforce_reduction', 'reported_reduction'),
    ('Synthetic is opening its robotaxi services to riders in six more cities',
     'concrete_operating_expansion', 'reported_expansion'),
])
def test_headline_can_report_a_company_action_without_an_excerpt(title, reason, status):
    result = decide(item(title), 'market_news')
    assert (result.disposition, result.reason, result.event_status) == ('digest', reason, status)
    assert result.evidence == title


@pytest.mark.parametrize('title', [
    'Synthetic considers $118 Million Credit Facility From Example',
    'Synthetic might secure $118 Million Credit Facility From Example',
    'Synthetic did not price a $281 Million Senior Notes Offering',
    'Synthetic granted FDA Fast Track designation',
    'Synthetic is seeking FDA Fast Track designation for locally advanced lung cancer',
    'Synthetic to pay $13M to expand its packaging factory',
    'Synthetic plans to lay off staff',
    'Synthetic may open its robotaxi service in six more cities',
])
def test_missing_evidence_does_not_establish_a_company_action(title):
    from news_event_evidence import reported_company_development
    assert reported_company_development(title) is None


def test_attributed_inquiry_establishes_reported_inquiry_and_keeps_yahoo_hourly():
    title = 'Synthetic, Example Under Investigation Over Possible Misuse of Data, Florida AG Says'
    result = decide(item(title), 'stock_news')
    assert (result.disposition, result.reason, result.event_status) == (
        'direct', 'attributed_active_inquiry', 'reported_inquiry')
    assert decide(item(title, provider='yahoo_priority'), 'stock_news').disposition == 'digest'
    assert decide(item(title.replace('Under', 'May Be Under',1)), 'stock_news').disposition == 'review'


def test_guidance_unchanged_with_new_context_uses_watched_issuer():
    title = ('Synthetic CFO: New export controls have not changed its growth forecast for next fiscal year, '
             'with demand still exceeding supply')
    watched = [('SYN', 'Synthetic')]
    result = decide(item(title), 'watchlist_news', watched=watched)
    assert (result.disposition, result.event_status) == ('digest', 'reported_guidance_unchanged')
    unrelated = title.replace('Synthetic CFO', 'Example CFO')
    assert decide(item(unrelated, ticker='SYN'), 'watchlist_news', watched=watched).disposition != 'digest'


def test_supply_disruption_requires_watched_subject_stoppage_and_reason_in_source():
    title = "Synthetic's supply chain stretched to limit by latest US export controls"
    body = 'Synthetic faces disruption, with shipments halted after new export controls.'
    watched = [('SYN', 'Synthetic')]
    result = decide(item(title, body), 'watchlist_news', watched=watched)
    assert (result.disposition, result.reason, result.evidence) == ('digest', 'reported_supply_disruption', body)
    for variant in (
        body.replace('Synthetic', 'Example'),
        body.replace('shipments halted', 'shipments may be halted'),
        body.replace('after new export controls', 'without an explanation'),
    ):
        assert decide(item(title, variant), 'watchlist_news', watched=watched).reason != 'reported_supply_disruption'


def test_watchlist_requires_direct_subject_and_yahoo_stays_hourly():
    watched = [('GOOGL', 'Alphabet Inc.'), ('MU', 'Micron Technology')]
    incidental = item("Bloom Energy’s $4.6 billion revenue goal could change its stock outlook", ticker='GOOGL')
    assert decide(incidental, 'watchlist_news', watched=watched).reason == 'watchlist_subject_not_verified'
    supported = item('Micron cuts its 2026 guidance after a supplier delay', provider='yahoo_priority')
    assert decide(supported, 'watchlist_news', watched=watched).disposition == 'digest'
    assert decide(supported, 'watchlist_news', watched=[watched[0]]).disposition == 'hold'


def test_filing_metadata_or_numeric_forecast_does_not_bypass_gate():
    stub = item('4 - PPG INDUSTRIES INC (0000079879) (Issuer)', 'Filed: 2026-12-01 AccNo: 000000 Size: 6 KB',
                provider='sec_edgar', source_kind='filing_metadata')
    assert decide(stub, 'stock_news').reason == 'public_news_sec_ownership_metadata'
    predicted = item('Synthetic will report Q3 results; EPS expected at $2.1')
    assert decide(predicted, 'stock_news').disposition == 'hold'


def test_regulatory_market_and_financial_events_are_not_missed():
    variants = (
        ("Example Pharma's drug gets Health Canada approval for weight loss", '', 'stock_news',
         'direct', 'named_regulatory_outcome'),
        ('UK Payments Regulator: We found evidence that payments margins may be overstated', '', 'market_news',
         'digest', 'attributed_regulatory_finding'),
        ('US manufacturing strengthens', 'The ISM PMI was at 55.4 in November.', 'market_news',
         'direct', 'measured_macro_release'),
        ('Synthetic shares fall 7.5% as third-quarter revenue grew 4.8%', '', 'stock_news',
         'digest', 'price_led_story_with_actual_result'),
        ('Synthetic to announce fourth quarter results on January 28', '', 'stock_news',
         'hold', 'scheduled_results_without_actuals'),
    )
    for title, excerpt, topic, disposition, reason in variants:
        verdict = decide(item(title, excerpt), topic)
        assert (verdict.disposition, verdict.reason) == (disposition, reason), verdict
        if disposition != 'hold':
            assert verdict.evidence in title or verdict.evidence in excerpt


def test_budget_release_does_not_elevate_forecasts_or_commentary():
    actual = 'France Budget Balance YTD (EUR) Oct: -134.2B (prev -159.2B)'
    assert decide(item(actual), 'market_news').reason == 'measured_macro_release'
    forecast = 'France budget balance expected to be -134.2B in October'
    assert decide(item(forecast), 'market_news').disposition == 'review'
    preview = 'France Budget Balance October preview; last year the deficit increased by 2%'
    assert decide(item(preview), 'market_news').disposition == 'hold'


def test_an_unrecognized_market_development_is_not_a_confirmed_rejection():
    row = item('Singapore Airlines backs struggling Air India with fresh funding')
    result = decide(row, 'market_news')
    assert (result.disposition, result.reason) == ('review', 'material_change_not_established')
    movement = item('Synthetic shares rose 12% after the company released an update')
    assert decide(movement, 'stock_news').disposition == 'review'


def test_routine_price_table_is_distinguished_from_an_unresolved_business_story():
    table = item('Currency Strength Chart: strongest NZD, weakest USD')
    assert decide(table, 'market_news').reason == 'price_or_market_recap'
    story = item('Synthetic shares down 4.3%; report says a customer has held talks with it to make AI chips')
    result = decide(story, 'stock_news')
    assert (result.disposition, result.reason) == ('review', 'catalyst_not_established')


@pytest.mark.parametrize('title,topic,expected', [
    ('Issuer books $1.2 billion net loss for third quarter', 'stock_news', 'specialist'),
    ('Issuer expected to book $1.2 billion loss in third quarter', 'stock_news', 'review'),
    ('Example Bank cuts Issuer target price to $105 from $115', 'stock_news', 'specialist'),
    ('Issuer announces a new target price for its smart home router', 'stock_news', 'review'),
    ('Fund reduced its Issuer stake from 8 million shares to 3 million shares', 'market_news', 'hold'),
    ('Activist fund increased its Issuer stake from 3 million shares and seeks a board seat', 'market_news', 'digest'),
    ('Oil futures settle at $61.25/bbl', 'market_news', 'hold'),
    ('Spot gold hits record high of $4400', 'market_news', 'review'),
    ('Issuer announced November total sales 150,000, down 9% from a year ago', 'stock_news', 'direct'),
    ('Issuer November total sales 150,000, -9% YoY', 'stock_news', 'direct'),
    ('Issuer previous November total sales 150,000, -9% YoY', 'stock_news', 'review'),
    ('Man sentenced to years for drug trafficking in a local case', 'market_news', 'hold'),
    ('Bank director sentenced for drug trafficking during an active sanctions and company inquiry',
     'market_news', 'review'),
])
def test_edits_do_not_turn_forecasts_or_sensitive_context_into_automatic_decisions(title, topic, expected):
    assert decide(item(title), topic).disposition == expected


def test_question_wrapper_does_not_replace_an_attested_watchlist_event():
    watched = [('NVDA', 'NVIDIA Corporation')]
    actual = item('Example and NVIDIA partnership expands with an operating data platform. But what will it cost?')
    assert decide(actual, 'watchlist_news', watched=watched).disposition == 'digest'
    maybe = item('Could Example and NVIDIA partnership expand with a new data platform?')
    assert decide(maybe, 'watchlist_news', watched=watched).disposition != 'digest'
    subpoena = item('NVIDIA shares fall as DOJ subpoenas it in the export probe')
    assert decide(subpoena, 'watchlist_news', watched=watched).reason == 'reported_regulatory_subpoena'
    incidental = item('Synthetic shares fall as DOJ subpoenas it in the export probe; NVIDIA shares gained')
    assert decide(incidental, 'watchlist_news', watched=watched).reason != 'reported_regulatory_subpoena'


def test_relay_signatures_and_rendered_copy_cannot_change_a_routine_remark():
    title = 'Regulator: We are very concerned about the threat of slowing growth'
    row = item(title, title + '\n(@publicfeed)', title_he='הריבית ירדה', summary_he='פורסמה החלטה',
               interpretation_he='הריבית תרד מחר')
    assert decide(row, 'market_news').reason == 'routine_remark_without_new_fact'
    with_original_detail = item(title, 'Official records show that an independent investigation opened today.')
    assert decide(with_original_detail, 'market_news').reason != 'routine_remark_without_new_fact'


def test_watchlist_reuses_specialist_decision_regardless_of_topic_flag(monkeypatch):
    rating = item("Example Bank cuts Nvidia's target price to $100 from $125")
    watched = [('NVDA', 'NVIDIA Corporation')]
    for flag in ('true', 'false'):
        monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED', flag)
        monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_THREAD_ID', '42')
        assert decide(rating, 'watchlist_news', watched=watched).topic == 'analyst_update'


@pytest.mark.parametrize('title,excerpt,topic,disposition,reason,status', [
    ('Issuer Q3 2026 Earnings', 'Adj. EPS $4.14, est. $3.44\nRev. $11.63B, est. $11.47B',
     'stock_news', 'specialist', 'reported_period_and_figures', 'actual_results'),
    ('Issuer Q3 2026 Earnings', 'Expected EPS $4.14\nConsensus revenue $11.63B',
     'stock_news', 'review', 'material_change_not_established', ''),
    ('Issuer Q3 2026 Earnings', 'EPS $4.14 expected\nRevenue $11.63B projected',
     'stock_news', 'review', 'material_change_not_established', ''),
    ('Issuer Nov Sales Results:', 'Nov Net Sales: $26.45B, +11.9% Y/Y\nOct Net Sales: $25B, +10.3% Y/Y',
     'stock_news', 'direct', 'published_monthly_sales', 'actual_results'),
    ('Issuer Nov Sales Results:', 'Oct Net Sales: $25B, +10.3% Y/Y',
     'stock_news', 'review', 'material_change_not_established', ''),
    ('President asks for military funding', 'The President urged Congress to approve a $2 billion military funding '
     'request, alleging $99 billion in unverified spending.',
     'market_news', 'direct', 'formal_budget_request', 'proposal'),
    ('Campaign discusses military funding', 'The President could urge Congress to approve a $2 billion military funding '
     'request.',
     'market_news', 'review', 'material_change_not_established', ''),
])
def test_release_formats_bind_figures_period_and_status(title, excerpt, topic, disposition, reason, status):
    result = decide(item(title, excerpt), topic)
    assert (result.disposition, result.reason, result.event_status) == (disposition, reason, status)
    if status:
        assert result.evidence in excerpt
        assert '$99 billion' not in result.evidence


def test_reported_probe_requires_direct_company_and_actions_not_requests():
    watched = [('NVDA', 'NVIDIA Corporation')]
    report = item('Nvidia revenue disclosures probed by key Senate Democrats')
    verdict = decide(report, 'watchlist_news', watched=watched)
    assert (verdict.disposition, verdict.event_status) == ('direct', 'reported_formal_action')
    for title in ('Example disclosures probed by Senate as traders compare Nvidia',
                  'Senate considers opening a probe into Nvidia revenue disclosures',
                  'Senate calls for a probe into Nvidia revenue disclosures'):
        assert decide(item(title), 'watchlist_news', watched=watched).event_status != 'reported_formal_action'


@pytest.mark.parametrize('title,ticker,name,lane,reason,status', [
    ('Google announces a $17 billion investment to develop a new data center campus in Georgia',
     'GOOGL', 'Alphabet Inc.', 'direct', 'announced_material_investment', 'announced_commitment'),
    ('Google announces a $5 million investment to upgrade an existing data center',
     'GOOGL', 'Alphabet Inc.', 'digest', 'announced_facility_investment', 'announced_commitment'),
    ('Micron has deals for most of its 2027 HBM supply. Now it needs to ramp up production',
     'MU', 'Micron Technology', 'digest', 'reported_supply_commitment', 'reported_business_action'),
    ('Other stocks rally — Micron inks deals past 2031, says future prices could rise',
     'MU', 'Micron Technology', 'digest', 'reported_supply_commitment', 'reported_business_action'),
    ('Google rolls out faster voice and translation models ahead of smart glasses launch',
     'GOOGL', 'Alphabet Inc.', 'digest', 'named_product_release', 'reported_product_availability'),
    ('DOJ sent subpoenas to Nvidia for help in chip smuggling probes',
     'NVDA', 'NVIDIA Corporation', 'direct', 'regulatory_request_for_information', 'reported_formal_action'),
    ("US Attorney General: DOJ isn't investigating Nvidia over chip sales",
     'NVDA', 'NVIDIA Corporation', 'direct', 'clarified_scope_of_inquiry', 'reported_formal_scope'),
])
def test_watchlist_evidence_identifies_the_company_and_meaningful_change(title, ticker, name, lane, reason, status):
    verdict = decide(item(title), 'watchlist_news', watched=[(ticker, name)])
    assert (verdict.disposition, verdict.reason, verdict.event_status) == (lane, reason, status)
    assert verdict.evidence in title
    if 'future prices' in title:
        assert 'future prices' not in verdict.evidence


@pytest.mark.parametrize('title', [
    'Google may announce a $17 billion investment to develop a new data center campus',
    'Google announces a $17 billion investment to develop a new data center campus if permits are granted',
    'Microsoft announces a $17 billion investment to develop a new data center campus; Alphabet shares rise',
    '$GOOGL | Microsoft announces a $17 billion investment to develop a new data center campus',
    'DOJ sent subpoenas to another company for information regarding Google',
    "US Attorney General: DOJ isn't investigating a different company over Google contracts",
    'Is Google set to roll out new voice and translation models next year?',
])
def test_watchlist_evidence_rejects_comparisons_forecasts_and_unbound_targets(title):
    verdict = decide(item(title), 'watchlist_news', watched=[('GOOGL', 'Alphabet Inc.')])
    assert verdict.reason not in {'announced_material_investment', 'announced_facility_investment',
                                  'clarified_scope_of_inquiry', 'regulatory_request_for_information',
                                  'named_product_release'}


def test_sworn_testimony_and_the_reported_source_stay_attributed():
    headline = 'NVIDIA CEO comments on overseas chip sales'
    excerpt = ('Nvidia CEO acknowledged under oath that some of the company’s AI chips had been diverted '
               'to China, according to a named member of Congress.')
    watched = [('NVDA', 'NVIDIA Corporation')]
    verdict = decide(item(headline, excerpt), 'watchlist_news', watched=watched)
    assert (verdict.disposition, verdict.event_status, verdict.evidence) == ('digest', 'attributed_testimony', excerpt)
    assert not decide(item(headline, excerpt.split(',')[0]), 'watchlist_news', watched=watched).event_status


@pytest.mark.parametrize('title,reason', [
    ('Fear & Greed Index: 34/100 - Fear|FJ', 'public_news_market_score_snapshot'),
    ('Trade representative interview on Fox Business ends|FJ', 'public_news_event_logistics'),
    ('Nvidia CEO ends presentation, leaves stage at GTC event. $NVDA|FJ', 'public_news_event_logistics'),
    ('Stocks to Watch Recap: Examplar Systems, Nvidia, Apple', 'public_news_symbol_roundup'),
    ("Here's How Many Shares of Nvidia You'd Need for $10,000 in Dividends", 'public_news_investment_hypothetical'),
    ('Metals - Global Strategic Business Report 2026: Secure Share of the Industry',
     'public_news_promotional_catalog'),
])
def test_filler_formats_cannot_be_promoted_by_relay_copy_or_ai(title, reason):
    quote = item(title, title + '\nSource: https://example.test/a\n(@relay)', interpretation_he='חשוב')
    assert decide(quote, 'market_news').reason == reason
    report = item(title, 'The central bank announced an emergency 25 basis point rate reduction.')
    assert decide(report, 'market_news').reason != reason


def test_a_roundup_can_include_real_news_when_the_headline_states_it():
    from news_public_noise import public_noise_reason

    assert public_noise_reason(item('Stocks to Watch: Synthetic cuts its guidance after supplier delay')) is None
    assert public_noise_reason(item('Stocks to Watch: Synthetic down 15%, Example')) is None
    assert public_noise_reason(item('Stocks to Watch: Synthetic Files for Bankruptcy, Example')) is None
    assert public_noise_reason(item('Central bank cut rates before the interview ends')) is None
    assert public_noise_reason(item('Regulator subpoenas Synthetic; CEO interview ends')) is None


@pytest.mark.parametrize('title,reason,status', [
    ("IMF: staff and Ukrainian authorities reach staff-level agreement on second and third reviews of Ukraine's $8.1 billion EFF|FJ",
     'official_financing_review_agreement', 'staff_level_agreement'),
    ('World Bank staff reached agreement on the first review of a credit facility',
     'official_financing_review_agreement', 'staff_level_agreement'),
    ('US military aircraft disable Angola-flagged M/T Fogas with precision munitions: CENTCOM|FJ',
     'attributed_commercial_maritime_action', 'reported_action'),
    ('Coast Guard detains commercial tanker M/T Cedar Dawn near the strait',
     'attributed_commercial_maritime_action', 'reported_action'),
])
def test_market_gate_accepts_attributed_events_at_their_actual_stage(title, reason, status):
    result = decide(item(title), 'market_news')
    assert (result.disposition, result.reason, result.event_status) == ('digest', reason, status)


@pytest.mark.parametrize('title', [
    'IMF staff might reach agreement on the first review of a financing program',
    'World Bank staff reach agreement on routine procurement policy',
    'Coast Guard denies it seized the tanker M/T Cedar Dawn near the strait',
    'Rumor: unidentified forces seized the tanker M/T Cedar Dawn near the strait',
    'Navy plans to detain tanker M/T Cedar Dawn',
])
def test_market_event_does_not_promote_rumors_or_routine_updates(title):
    from news_confirmed_market_event import confirmed_market_event

    assert confirmed_market_event(title) is None


def test_editorial_routes_analyst_target_and_holds_dividend_history(monkeypatch):
    from news_hourly_digest import _route

    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED', 'true')
    monkeypatch.setenv('TELEGRAM_NEWS_YAHOO_HOURLY_ONLY_ENABLED', 'true')
    monkeypatch.setattr('news_hourly_digest._required', lambda row: True)
    update = item('BMO Cut Its Vistra Target to $190 From $196. It Still Sees 47% Upside', provider='yahoo_priority')
    assert decide(update, 'stock_news').topic == 'analyst_update'
    assert _route(update, 'stock_news', 'מחיר היעד עודכן') == 'analyst_update'
    for title in ('Agency cuts its spending target to $190 from $196',
                  'Broker cuts Cedar target to $196 from $190'):
        assert _route(item(title), 'stock_news', 'מחיר היעד עודכן') == 'market_news'
    history = item('Cedar Has Raised Its Dividend for 16 Straight Years, but the Raises Keep Getting Smaller')
    assert decide(history, 'stock_news').reason == 'public_news_dividend_history_without_new_terms'
    fresh_terms = item(history['title'], 'Cedar declared a quarterly dividend of $0.65 per share with a record date of December 20.')
    assert decide(fresh_terms, 'stock_news').reason != 'public_news_dividend_history_without_new_terms'


def test_financing_copy_must_preserve_staff_level():
    from news_public_facts import message_reason

    row = item('IMF staff reached staff-level agreement on the first review of the extended fund facility')
    assert message_reason(row, 'קרן המטבע הגיעה להסכמה בדרג המקצועי על הסקירה הראשונה') is None
    assert message_reason(row, 'קרן המטבע אישרה את העברת הכספים')
    assert message_reason(row, 'הושגה הסכמה בדרג המקצועי והמימון הועבר')


def test_digest_folds_attributed_financing_updates_without_dropping_new_figures():
    from news_hourly_digest import _fold_story, _story

    def row(title):
        return _story(dict(title=title, url='', published_at='2026-12-06T14:14:00Z'))

    first = row("IMF staff reach agreement on second and third reviews under Ukraine's extended fund facility")
    better = row("IMF staff reach staff-level agreement on second and third reviews of Ukraine's $8.1 billion EFF")
    original = dict(title='הושגה הסכמה בדרג המקצועי', tickers=[])
    added = dict(title='הושגה הסכמה בדרג המקצועי על סקירת התוכנית בהיקף 8.1 מיליארד דולר', tickers=[])
    assert first.market_identity == better.market_identity and first.market_identity
    assert _fold_story(first, original, [(better, added)], '') == (added, '')
    assert _fold_story(better, added, [(first, original)], '') == (original, added['title'])


_NOW = 'ServiceNow (NOW) Outperformed as AI Contract Value Crosses $1 Billion Threshold'


@pytest.mark.parametrize('headline', [
    _NOW,
    'Synthetic Underperformed as Quarterly Sales Dropped 12%',
    'Example Outperformed the Index After Contract Value Exceeded $2 Billion',
])
def test_unanchored_performance_recap_does_not_become_current_news(headline):
    for excerpt in ('', headline):
        source = item(headline, excerpt, provider='yahoo_priority', published_at='2026-12-24T16:37:35Z')
        result = decide(source, 'stock_news')
        assert (result.disposition, result.reason) == ('hold', 'retrospective_without_current_result')


@pytest.mark.parametrize('headline', [
    _NOW + ' in Q3 2026',
    'Synthetic Outperformed Today as Sales Grew 5%',
    'Example Outperformed in the Third Quarter as Revenue Fell 5%',
    'Example Outperformed as FDA Approved Its New Drug',
    'Analyst upgrades Example to Outperform with a price target of $90',
    'Example AI Contract Value Crosses $1 Billion Threshold',
])
def test_dated_performance_and_fresh_events_are_not_undated_recaps(headline):
    assert decide(item(headline, provider='yahoo_priority'), 'stock_news').reason != 'retrospective_without_current_result'


def test_undated_relative_performance_never_queues_a_general_notice(isolated, monkeypatch):
    from datetime import datetime, timezone
    from news_hourly_digest import queue_or_send
    from news_publication_gate import FLAG, publication_decision

    for key, value in {
        'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
        'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
        'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
        'TELEGRAM_MARKET_NEWS_THREAD_ID': '21', 'TELEGRAM_STOCK_IMPACT_LABELS_ENABLED': 'true',
        'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true', 'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true',
        'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true', FLAG: 'true',
    }.items():
        monkeypatch.setenv(key, value)
    row = item(_NOW, provider='yahoo_priority', id=55, scope='universe', ticker='NOW',
               published_at='2026-12-24T16:37:35Z', content_hash='v1')
    shown = 'ServiceNow הציגה ביצועי יתר כאשר ערך חוזי הבינה המלאכותית חצה מיליארד דולר'
    with isolated() as conn:
        cur = conn.cursor()
        verdict = publication_decision(cur, row, 'stock_news', ['NOW'])
        assert verdict and verdict.disposition == 'hold'
        assert not queue_or_send(cur, row, 'stock-news:55:v1:NOW', 'stock_news', shown,
                                 datetime(2026, 12, 24, 19, 17, tzinfo=timezone.utc), title=shown, tickers=['NOW'])
        assert not conn.execute("SELECT 1 FROM scanner_telegram_outbox WHERE event_type IN ('stock_news','news_digest')").fetchone()
