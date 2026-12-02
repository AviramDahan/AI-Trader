import json

import pytest

from news_publication_gate import decide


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
