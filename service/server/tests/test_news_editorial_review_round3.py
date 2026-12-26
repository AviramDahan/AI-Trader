"""Reproduce independent review variants at translation, intake and delivery gates."""
from unittest.mock import Mock

import pytest

from test_news_editorial_consolidated import NOW, row
from test_news_editorial_resilience import CASH, news, feed
from test_sec_intelligence import isolated
from news_publication_gate import decide
from news_public_noise import public_noise_reason
from news_event_timing import supplier_bankruptcy_subject
import news_pipeline as pipeline
import news_source_signals as signals


@pytest.mark.parametrize('bad', [
    'החברה אישרה הפסד של 80 מיליון דולר, אנליסטים מתחקים אחר הגורם',
    'אנליסטים העריכו את חומרת האירוע, והחברה דיווחה על הפסד של 80 מיליון דולר',
    'אנליסטים מעריכים שהחברה אישרה הפסד של 80 מיליון דולר',
    'החברה אישרה הפסד של כ־80 מיליון דולר',
    'החברה אישרה הפסד של 80 מיליוני דולרים',
    'אנליסטים מתחקים אחר 80 מיליון דולר והחברה אישרה את הסכום',
    'לפי הערכת אנליסטים, החברה דיווחה על הפסד של 80 מיליון דולר',
    'אנליסטים העריכו את חומרת האירוע והחברה הפסידה 80 מיליון דולר',
    'החברה דיווחה על הפסד של 80,000 אלפי דולרים',
    'אנליסטים העריכו, החברה הפסידה 80 מיליון דולר',
    'לפי הערכת אנליסטים, ההפסד הוא 80 מיליון דולר והחברה אישרה את הסכום',
    'אנליסטים העריכו את חומרת האירוע, וההפסד הוא 80 מיליון דולר',
    'אנליסטים מעריכים שהחברה אישרה שההפסד הוא 80 מיליון דולר',
])
def test_estimate_cannot_be_company_fact_at_translation_and_delivery(bad, news, isolated, monkeypatch):
    import news_quality
    from news_hourly_digest import queue_or_send
    from news_public_importance import outbox_publication_check

    assert not signals.estimated_amounts_supported(CASH, '', bad)
    monkeypatch.setattr(news_quality, 'news_call', Mock(return_value=dict(
        title_he=bad, summary_he='', interpretation_he='')))
    monkeypatch.setattr(news_quality, '_public_duplicate', lambda *a: 0)
    with pytest.raises(ValueError, match='news_incident_qualifier_missing'):
        news_quality.translate_public_news(dict(id=1, scope='market', title=CASH,
                                                provider='telegram_channels'), explain=True)
    with isolated() as conn:
        cur = conn.cursor()
        cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,title_he,publisher,url,published_at,
            fetched_at,provider,content_hash,analysis_status,quality_version)
            VALUES('fixture','market',?,?,'Fixture','https://example.test/',?,?,'telegram_channels','v1','public_translated',4)""",
            (CASH, bad, NOW.isoformat(), NOW.isoformat()))
        item = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?', (cur.lastrowid,)).fetchone())
        key = f"market-news:{item['id']}:v1"
        assert not queue_or_send(cur, item, key, 'market_news', bad, NOW, title=bad, detail='')
    assert outbox_publication_check(dict(dedupe_key=key, event_type='market_news', message=bad)) == (
        False, 'news_incident_qualifier_missing')


@pytest.mark.parametrize('good', [
    'אנליסטים מתחקים אחר 80 מיליון דולר',
    'לפי החברה נגנבו כספים ואנליסטים מתחקים אחר 80 מיליון דולר',
    'לפי הערכת אנליסטים, נגנבו כ־80 מיליוני דולרים',
    'החברה דיווחה על פריצה, והחוקרים מעריכים את ההפסד בכ־80 מיליון דולר',
    '80 מיליון דולר לפי הערכת אנליסטים',
    'אנליסטים העריכו שההפסד עומד על 80 מיליון דולר',
    'החוקרים העריכו את סך ההפסד בכ־80 מיליון דולר',
])
def test_estimate_qualified_positive_controls(good):
    assert signals.estimated_amounts_supported(CASH, '', good)


@pytest.mark.parametrize('source', [
    'Coinbase reports a breach; analysts put its losses at $80 million',
    'Coinbase reports a breach; according to security researchers, $80 million was stolen',
    'Coinbase reports a breach; analysts\' estimate of losses is $80 million',
])
def test_source_estimate_paraphrases_preserve_attribution(source):
    assert not signals.estimated_amounts_supported(source, '', 'החברה דיווחה על הפסד של 80 מיליון דולר')
    assert signals.estimated_amounts_supported(source, '', 'לפי הערכת אנליסטים, נגנבו 80 מיליון דולר')


@pytest.mark.parametrize('good', [
    'לפי החברה נגנבו כספים ואנליסטים מתחקים אחר 80 מיליוני דולרים',
    'לפי הערכת אנליסטים, ההפסד הוא כ־80 מיליון דולר',
    'לפי הערכת אנליסטים, ההפסד כ־80 מיליון דולר',
    'אנליסטים מעריכים שהגניבה היא כ־80 מיליון דולר',
    'לפי הערכת אנליסטים, הנזקים הם כ־80 מיליון דולר',
    'לפי הערכת אנליסטים, הגניבות הן כ־80 מיליון דולר',
])
def test_qualified_estimate_still_translates_and_passes_retained_gate(good, news, isolated, monkeypatch):
    import news_quality
    from news_public_importance import outbox_publication_check
    monkeypatch.setattr(news_quality, 'news_call', Mock(return_value=dict(
        title_he=good, summary_he='', interpretation_he='')))
    monkeypatch.setattr(news_quality, '_public_duplicate', lambda *a: 0)
    result = news_quality.translate_public_news(dict(id=1, scope='market', title=CASH,
                                                     provider='telegram_channels'), explain=True)
    assert result['title_he'] == good
    with isolated() as conn:
        cur = conn.cursor()
        cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,title_he,publisher,url,published_at,
            fetched_at,provider,content_hash,analysis_status,quality_version)
            VALUES('fixture','market',?,?,'Fixture','https://example.test/',?,?,'telegram_channels','v1','public_translated',4)""",
            (CASH, good, NOW.isoformat(), NOW.isoformat()))
        key = f"market-news:{cur.lastrowid}:v1"
    assert outbox_publication_check(dict(dedupe_key=key, event_type='market_news', message=good))[0]


def test_real_company_confirmed_loss_positive():
    assert signals.estimated_amounts_supported(
        'Coinbase confirms hackers stole $80 million in corporate cash', '',
        'החברה אישרה הפסד של 80 מיליון דולר')


@pytest.mark.parametrize('title', [
    'Costco supplier Savvy Cie files for Chapter 11 bankruptcy in Delaware',
    'Costco supplier Savvy Cie files for Chapter 11 bankruptcy protection with the US bankruptcy court',
    'Savvy Cie, a supplier to Costco, files for Chapter 11 bankruptcy in Delaware on December 26, 2026',
    'Costco supplier files for Chapter 11 bankruptcy in Delaware',
    'Costco vendor seeks bankruptcy protection amid rising debts',
    'Costco supplier Savvy Cie files for Chapter 11 bankruptcy on Friday',
    'Costco supplier Savvy Cie files for Chapter 11 bankruptcy, in Delaware',
    'Costco supplier e.l.f. example files for Chapter 11 bankruptcy in Delaware',
])
def test_filing_modifier_never_makes_customer_the_debtor(title):
    item = row(title, scope='watchlist')
    assert supplier_bankruptcy_subject(title) in ('Savvy Cie', '')
    assert not pipeline._notification_subject(item, 'COST', 'Costco', watchlist=True)
    assert decide(item, 'watchlist_news', watched=[('COST', 'Costco')]).disposition in ('hold','review')
    if 'Savvy Cie' in title:
        assert pipeline._notification_subject(item, 'SAVV', 'Savvy Cie', watchlist=True)


def test_filing_location_preserves_date_and_direct_consequences():
    assert public_noise_reason(row('Costco supplier Savvy Cie files for Chapter 11 bankruptcy in Delaware on Dec. 8, 2026')) == 'public_news_historical_bankruptcy_filing'
    assert not public_noise_reason(row('Costco supplier Savvy Cie files for Chapter 11 bankruptcy in Delaware on Dec. 26, 2026'))
    assert pipeline._notification_subject(row('Costco files for Chapter 11 bankruptcy in Delaware'), 'COST', 'Costco')
    assert not public_noise_reason(row('Costco supplier files for Chapter 11 bankruptcy; Costco cuts quarterly guidance'))
    assert public_noise_reason(row('Savvy Cie files for Chapter 11 bankruptcy',
        'Savvy Cie filed for Chapter 11 bankruptcy in Delaware on December 8, 2026.'))
    assert not public_noise_reason(row('Savvy Cie files for Chapter 11 bankruptcy',
        'Savvy Cie filed for Chapter 11 bankruptcy in Delaware. The subsidiary opened on December 8, 2026.'))


def test_venue_modified_supplier_never_assigned_to_customer_at_intake(feed, monkeypatch):
    item = dict(feed.item('yahoo_priority','https://finance.yahoo.com/news/supplier.html','COST'),
                title='Costco supplier Savvy Cie files for Chapter 11 bankruptcy in Delaware',
                source_excerpt='', provider_tickers=['COST','SAVV'], age_hours=1)
    monkeypatch.setattr(pipeline, '_priority_tickers', lambda *a: ([('COST','Costco'),('SAVV','Savvy Cie')], {}, 'fixture'))
    monkeypatch.setattr('news_events.yahoo_metadata.fetch_news', lambda *a: [item])
    result = pipeline._fetch_yahoo_priority({}, feed.clock)
    assert result['metrics']['rejected_assignment'] == 1
    assert len(result['items']) == 1 and result['items'][0]['tickers'] == ['SAVV']


@pytest.mark.parametrize('title', [
    'Nova signs a contract with a chip supplier',
    'Nova signs a contract with a software vendor',
    'Nova wins a contract from a US-based cloud services provider',
    'Nova signs a supply agreement with its longtime electronics distributor',
    'Nova signs a contract with a leading global semiconductor manufacturer',
    'Nova signs a licensing agreement with an AI software company',
])
def test_anonymous_role_with_modifiers_not_material(title):
    assert not signals.issuer_action(title, lambda s: s == 'Nova')
    item = row(title, scope='watchlist')
    assert decide(item, 'watchlist_news', watched=[('NOVA', 'Nova Corporation')]).disposition in ('hold','review')


@pytest.mark.parametrize('title', [
    'Nova signs a contract with a supplier for five years',
    'Nova signs a contract with Vector',
    'Nova signs a $500 million contract with a chip supplier',
    'Nova signs a multi-year supply contract with a software vendor',
    'Nova signs a contract with chip supplier Vector',
    'Nova signs a contract with Taiwan Semiconductor Manufacturing Company',
    'Nova signs a contract with The Coca-Cola Company',
    'Nova signs a three-year contract with a chip supplier',
    'Nova signs a contract with the Department of Defense',
])
def test_actual_contract_terms_or_named_counterparty_still_eligible(title):
    assert signals.issuer_action(title, lambda s: s == 'Nova')
    assert decide(row(title, scope='watchlist'), 'watchlist_news', watched=[('NOVA','Nova Corporation')]).disposition in ('direct','digest')
