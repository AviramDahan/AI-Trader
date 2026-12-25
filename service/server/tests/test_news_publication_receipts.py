import json

from news_publication_receipts import duplicate, evidence


def source(title, excerpt='', at='2026-12-04T08:00:00Z'):
    return dict(title=title, published_at=at, provider='telegram_channels',
                source_facts_json=json.dumps({'source_excerpt': excerpt}))


def test_receipts_are_scoped_by_effective_topic_epoch_audience_and_source_date(monkeypatch):
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-100123')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '21')
    monkeypatch.setenv('TELEGRAM_COMPANY_REPORTS_THREAD_ID', '21')
    monkeypatch.setenv('TELEGRAM_PERSONAL_NEWS_THREAD_ID', '42')
    title = 'Synthetic reports third quarter financial results after raising guidance'
    visible = 'סינתטיק פרסמה את תוצאות הרבעון השלישי ועדכנה את התחזית'
    base = source(title)
    saved = evidence(base,visible,'company_report',(),5)
    assert duplicate(evidence(base,visible,'company_report',(),5),[saved])
    assert not duplicate(evidence(base,visible,'market_news',(),5),[saved])
    assert not duplicate(evidence(base,visible,'company_report',(),6),[saved])
    assert not duplicate(evidence(source(title,at='2026-12-05T08:00:00Z'),visible,'company_report',(),5),[saved])
    watch = evidence(base,visible,'watchlist_news',('SYN',),5)
    assert not duplicate(evidence(base,visible,'watchlist_news',('EXA',),5),[watch])
    monkeypatch.setenv('TELEGRAM_COMPANY_REPORTS_THREAD_ID', '51')
    assert not duplicate(evidence(base,visible,'company_report',(),5),[saved])


def test_receipts_do_not_infer_a_correction_or_fact_missing_from_visible_copy(monkeypatch):
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-100123')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '21')
    title = 'Synthetic raises full year outlook to 63 million dollars'
    shown = 'סינתטיק העלתה תחזית ל־63 מיליון דולר'
    saved = evidence(source(title),shown,'market_news',(),0)
    assert saved
    assert evidence(source(title),shown.replace('63','62'),'market_news',(),0) is None
    assert evidence(source('Correction: '+title),shown,'market_news',(),0) is None
    assert not duplicate(evidence(source(title.replace('63','64')),shown.replace('63','64'),'market_news',(),0),[saved])
    extra = source(title,'The previous guidance was 50 million dollars.')
    assert not duplicate(evidence(extra,shown+' (קודם 50 מיליון דולר)','market_news',(),0),[saved])


def test_attributed_maritime_repeats_only_for_same_vessel_action_and_facts(monkeypatch):
    monkeypatch.setenv('TELEGRAM_CHAT_ID','-100123')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID','21')
    title = 'Coast Guard seizes commercial tanker M/T Cedar Dawn near the strait'
    repeat = 'Commercial tanker update: Coast Guard seized M/T Cedar Dawn after it entered restricted waters'
    copy = 'משמר החופים השתלט על המכלית סידר דון'
    first = evidence(source(title),copy,'market_news',(),0)
    assert first and first['structured']
    assert duplicate(evidence(source(repeat),copy,'market_news',(),0),[first])
    assert not duplicate(evidence(source(repeat.replace('Cedar Dawn','Blue Tide')),copy,'market_news',(),0),[first])
    assert not duplicate(evidence(source(title.replace('seizes','releases')),copy,'market_news',(),0),[first])
    assert not duplicate(evidence(source(repeat+' with 18 passengers'),copy+' עם 18 נוסעים','market_news',(),0),[first])


def test_watchlist_payment_requires_same_source_facts_and_visible_amount(monkeypatch):
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-100123')
    monkeypatch.setenv('TELEGRAM_PERSONAL_NEWS_THREAD_ID', '41')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '41')
    title = 'Acme Cloud to pay $1 billion and let customers opt out of its service in FTC settlement'
    shown = 'אקמי תשלם מיליארד דולר ותאפשר ללקוחות לוותר על השירות במסגרת הסדר עם ה-FTC'

    def proof(headline, visible=shown, *, excerpt='', topic='watchlist_news', tickers=('ACME',)):
        return evidence(source(headline, excerpt), visible, topic, tickers, 1)

    saved = proof(title)
    assert saved
    repeat = 'Exclusive - ' + title
    assert duplicate(proof(repeat, 'במיוחד - ' + shown, excerpt=repeat), [saved])
    assert duplicate(proof(title + ' $ACME|FJ'), [saved])
    assert not duplicate(proof(title + ' $OTHER|FJ'), [saved])
    assert not duplicate(proof(repeat, tickers=('OTHER',)), [saved])
    assert not duplicate(proof(repeat, topic='position_news'), [saved])
    assert not duplicate(proof(repeat, topic='market_news'), [saved])
    assert not duplicate(proof(repeat, excerpt='The opt-out now also applies to universities.'), [saved])
    for changed in ('Correction: ' + title, title.replace('customers', 'suppliers'),
                    title.replace('FTC', 'SEC'), title.replace('to pay', 'ordered to pay'),
                    title.replace('to pay', 'may pay'), title + ' pending court approval'):
        assert not duplicate(proof(changed), [saved])
    assert proof(title, shown.replace('מיליארד דולר', 'סכום כסף')) is None
    assert proof(title, shown.replace('מיליארד', 'מיליון')) is None
    assert proof(title, shown.replace('מיליארד', '1 מיליון')) is None
    assert proof(title, shown.replace('מיליארד', '2 מיליארד')) is None
    assert proof(title.replace('$1', '$2')) is None
    assert proof(title.replace('$1', '€1')) is None


def test_market_facts_in_body_require_exact_evidence_and_confirmed_audience(monkeypatch):
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-100123')
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '21')
    title = 'Regional power supply under pressure during the winter cold spell'
    body = 'The region opened 4 facilities in the north.'
    shown = 'אספקת החשמל באזור תחת לחץ בשל גל הקור'

    def proof(text=body, headline=title, epoch=8, date='2026-12-24', provider='telegram_channels'):
        story = source(headline, text, date + 'T07:00:00Z')
        return evidence(dict(story, provider=provider), shown, 'market_news', (), epoch)

    first = proof('JUST IN: ' + title + '\n' + body + '\n@LocalFeed', 'JUST IN: ' + title)
    assert first and first['structured'].startswith('exact:')
    assert duplicate(proof(provider='other_wire'), [first])
    assert duplicate(proof(body + '\nSource: News Channel\n@OtherFeed', 'Breaking: ' + title), [first])
    long_body = body + ' Details.' * 240
    original = proof(long_body)
    assert not original or not duplicate(proof(long_body + ' Correction: only two facilities.'), [original])
    assert not duplicate(proof(epoch=9), [first])
    assert not duplicate(proof(date='2026-12-25'), [first])
    assert not duplicate(proof(headline=title.replace('winter', 'spring')), [first])
    for changed in (body.replace('4', '5'), body.replace('north', 'south'),
                    body.replace('opened', 'has not opened'), 'Correction: ' + body,
                    body + '\n@OtherFeed\nTwo more are planned.', body + '\nSource: 4 more sites opened'):
        assert not duplicate(proof(changed), [first])
    monkeypatch.setenv('TELEGRAM_MARKET_NEWS_THREAD_ID', '23')
    assert not duplicate(proof(), [first])


def test_credit_normalization_is_telegram_only_and_preserves_substantive_edits():
    from news_pipeline import _event_version
    title = 'Regional power supply update'
    body = 'The utility opened a new facility.'
    def version(text, provider='telegram_channels'):
        return _event_version(dict(title=title, source_excerpt=text, provider=provider))

    for suffix in ('\n@MarketFeed', '\n🟢 Source: Local News Channel\n\n@MarketFeed'):
        assert version(body) == version(body + suffix)
        assert version(body, 'wire') != version(body + suffix, 'wire')
    for update in ('\n@MarketFeed denied the report.', '\nSource: new information', '\nAdditional details.'):
        assert version(body) != version(body + update)

    # A handle can be a fact (the new account), not a relay signature.
    for clause in ('The new account:', 'The company now uses', 'Follow updates at'):
        assert version(clause + '\n@AlphaCorp') != version(clause + '\n@BetaCorp')
