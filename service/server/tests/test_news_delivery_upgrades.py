"""Regression checks for the conservative public news shortcuts."""
from datetime import datetime, timezone
import json
from unittest.mock import Mock

import pytest


def test_exact_source_shortcut_checks_delivered_facts_and_audience(monkeypatch):
    from news_publication_receipts import already_sent_exact_market_source, evidence

    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-1004321')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '21')
    monkeypatch.setattr('news_events.control.state', lambda _: {'epoch': 2})
    now = datetime(2026, 12, 5, 10, tzinfo=timezone.utc)
    source = dict(title='Cedar Industries signs $50 million supply agreement',
                  published_at='2026-12-05T09:00:00Z', provider='telegram_channels')
    receipt = evidence(source, source['title'], 'market_news', (), 2)
    assert receipt
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = {'value_json': json.dumps(
        [{**receipt, 'sent_at': '2026-12-05T09:10:00.000000Z'}])}
    assert already_sent_exact_market_source(conn, source, now)
    assert not already_sent_exact_market_source(conn, {**source, 'title': source['title'].replace('50', '60')}, now)
    assert not already_sent_exact_market_source(conn, {**source, 'title': 'Correction: '+source['title']}, now)
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '22')
    assert not already_sent_exact_market_source(conn, source, now)


@pytest.mark.parametrize('title,expected', [
    ('Cedar Networks Files for Chapter 11', True),
    ('Cedar Networks Plans to File for Chapter 11', False),
    ('Example Bank Cuts Cedar Networks Price Target from $30 to $20', False),
    ('Cedar Networks announces a new software platform', False),
])
def test_yahoo_immediate_exception_requires_verified_current_issuer_action(title, expected):
    from news_publication_gate import decide

    row = dict(title=title, provider='yahoo_priority', source_kind='verified_wire_release',
               publisher='Business Wire', url='https://finance.yahoo.com/news/example-182601311.html')
    assert (decide(row, 'stock_news').reason == 'confirmed_urgent_issuer_release') == expected
    assert decide({**row, 'publisher': 'News Desk'}, 'stock_news').disposition != 'direct'


def test_previews_and_explicit_retrospectives_cannot_be_published_as_actuals():
    from news_publication_gate import decide
    from news_public_facts import UNGROUNDED, message_reason

    assert decide({'title':'Gear Up for Cedar Q4 Earnings: Metrics to Watch'}, 'stock_news').reason == (
        'scheduled_results_without_actuals')
    assert decide({'title':'Revisiting Cedar Q2 Earnings and Revenue'}, 'stock_news').reason == (
        'retrospective_without_current_result')
    original = {'title':'Cedar Agrees to Sell a Semiconductor Facility'}
    assert message_reason(original, 'סידר חתמה על הסכם למכירת מתקן') is None
    assert message_reason(original, 'סידר השלימה את המכירה') == UNGROUNDED
    recap = dict(title='Cedar recaps results reported on 2026-11-04', published_at='2026-12-05T09:00:00Z')
    assert decide(recap,'stock_news').event_status=='historical_event'
    assert not decide(dict(recap,published_at='2026-11-04T09:00:00Z'),'stock_news').event_status
    current = dict(title='Cedar signs a $200 million supply contract',
                   source_facts_json=json.dumps({'source_excerpt':'The investor letter discussed first quarter growth.'}))
    assert decide(current,'stock_news').disposition=='direct'


def test_macro_increment_keeps_only_novel_fields_and_requires_exact_period():
    from news_macro_release_groups import digest_increment, render

    prior = 'US Univ. Of Michigan 1 Yr Inflation Dec 2026 P: 3.5% (est 3.5%; prev 3.7%)'
    current = 'US Univ. Of Michigan Sentiment Dec 2026 P: 55.7 (est 53.0; prev 51.5)'
    conn = Mock()
    conn.execute.return_value = [dict(title=prior, source_facts_json='{}',
        message=render('michigan','dec',{'inflation_1y':('3.5%','3.5%','3.7%','')},edition='ראשוני',year='2026'))]
    stamp='2026-12-05T09:00:00Z'
    now=datetime(2026,12,5,9,2,tzinfo=timezone.utc)
    duplicate = dict(title=prior,published_at=stamp)
    assert digest_increment(conn, duplicate, now)==''
    increment = digest_increment(conn, dict(title=current,published_at=stamp), now)
    assert '55.7' in increment and '3.7%' not in increment
    assert digest_increment(conn, dict(title=current.replace('2026','2027'),published_at=stamp), now) is None


def test_admin_reports_editorial_reason_instead_of_generic_analysis_status():
    from news_observability import editorial_stage_reason

    row=dict(job_error='publication_gate_hold:scheduled_results_without_actuals',reason=None,stage='analyzed')
    assert editorial_stage_reason(row)=='scheduled_results_without_actuals'
    assert editorial_stage_reason(dict(row,job_error='stale_content',stage='stale_skipped'))=='stale_content'


def test_regional_macro_dedup_separates_adjustment_bases_and_preserves_signed_values():
    from news_macro_release_groups import combine, parse, regional_copy_matches, render
    from news_public_facts import message_reason

    adjusted = 'Switzerland Unemployment Rate SA Nov: 3.1% (est 3.1%; prev 3.1%)'
    alias = 'SWISS UNEMPLOYMENT RATE ADJUSTED ACTUAL 3.1% (FORECAST 3.1%, PREVIOUS 3.1%) $MACRO|FJ'
    raw = 'SWISS UNEMPLOYMENT RATE UNADJUSTED ACTUAL 3.1% (FORECAST 3.1%, PREVIOUS 3.0%) $MACRO|FJ'
    lead = parse(adjusted, raw)
    same = parse(alias, '')
    distinct = parse(raw, '')
    assert lead.family == same.family == distinct.family
    assert combine(lead.figures, same.figures)[1] == {}
    merged, addition = combine(lead.figures, distinct.figures)
    assert set(addition) == {'swiss_nsa'}
    combined = render(lead.family, lead.period, merged)
    assert all(regional_copy_matches(title, combined) for title in (adjusted, alias, raw))
    assert not regional_copy_matches(adjusted, combined.replace('3.1%', '3.0%'))

    budget = 'Sweden Budget Balance (SEK) Oct: 29.6B (prev-14.5B)'
    parsed = parse(budget, '')
    assert parsed.figures == {'sweden_balance_sek': ('29.6B', '', '-14.5B', '')}
    copy = render(parsed.family, parsed.period, parsed.figures)
    assert message_reason({'title': budget}, copy) is None
    assert message_reason({'title': budget}, copy.replace('-14.5B', '14.5B'))
    assert message_reason({'title': budget}, copy.replace('29.6B', '29.6M'))
    assert parse('Switzerland Unemployment Rate preview (est 3.1%)', '') is None


def test_norway_cpi_followup_keeps_new_core_figures_only():
    from news_macro_release_groups import combine, parse, render

    month = parse('NORWEGIAN CPI MOM ACTUAL -0.1% (FORECAST -0.1%, PREVIOUS 0.3%) $MACRO|FJ','')
    year = parse('NORWEGIAN CPI YOY ACTUAL 3.3% (FORECAST 3.3%, PREVIOUS 3.6%) $MACRO|FJ','')
    title = 'Norway CPI (Y/Y) Nov: 3.3% (est 3.3%; prev 3.6%)'
    excerpt = title + '\n- CPI (M/M): -0.1% (est -0.1%; prev 0.3%)\n' + (
        '- CPI Underlying (Y/Y): 3.0% (est 2.9%; prev 2.7%)\n'
        '- CPI Underlying (M/M): 0.0% (est -0.1%; prev 0.3%) ()')
    full = parse(title, excerpt)
    known, _ = combine(month.figures, year.figures)
    _, new = combine(known, full.figures)
    assert full.period == 'nov'
    assert set(new) == {'norway_core_mom','norway_core_yoy'}
    assert new['norway_core_mom'] == ('0.0%', '-0.1%', '0.3%', '')
    update = render(full.family, full.period, new, addition=True)
    assert '3.3%' not in update
    assert 'נתונים נוספים' in update
