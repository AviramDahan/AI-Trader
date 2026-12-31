"""Only local observations, no provider requests or queue connections."""
from dataclasses import replace
import pytest
from admission_shadow import Sample
from shadow_batch import evaluate, Input, select
from event_shadow import proposals

STAMP='2026-07-07T11:05:00Z'
END='2026-07-07T11:06:00Z'
NEWS='Federal Reserve cuts rates by 25 basis points'


def row(key='a',title=NEWS,**kw):
    return replace(Sample(key,'fixture',title,published=STAMP,provider='yahoo_priority',
                          url='https://finance.yahoo.com/news/story',original_publisher='Market Desk'),**kw)


def run(*items,receipts=()):
    return proposals(items,cutoff=STAMP,as_of=END,receipts=receipts)


@pytest.mark.parametrize('fields,category',[
    (dict(original_publisher='Market Desk Opinion'),'opinion'),
    (dict(url='https://news.example.org/opinion/article'),'opinion'),
    (dict(source_kind='evergreen'),'retrospective'),
    (dict(source_kind='sponsored'),'affiliate'),
    (dict(excerpt='We may earn a commission on purchases.'),'affiliate'),
    (dict(title='Court approves $25 million settlement: How to file a claim'),'claim_administration'),
    (dict(title='Cedar raised its dividend 5% this year while Pine raised its payout 3%',
          topic='stock_news'),'retrospective')])
def test_editorial_review(fields,category):
    s=row(**fields)
    d=evaluate([s])[s.key]
    assert d['source']['category']==category
    assert not d['candidate'] and not run(Input(s,STAMP))[0]


@pytest.mark.parametrize('title',[NEWS,'Court approves $25 million wage settlement',
    'Cedar wins $45 million contract','Cedar reports quarterly earnings of $5 per share'])
def test_preserve_news(title):
    s=row(title=title)
    d=evaluate([s])[s.key]
    assert d['baseline'] and d['candidate']
    assert d['source']['publisher']=='Market Desk'
    assert d['source']['domain']=='finance.yahoo.com'
    assert run(Input(s,STAMP))[0]


def test_syndicated_same_event():
    first=Input(row('agg',published=END),END,release='rate-decision')
    original=Input(row('official',provider='federal_reserve',original_publisher='Central Bank'),STAMP,release='rate-decision')
    for observations in ((first,original),(original,first)):
        picks,_=run(*observations)
        assert [v['key'] for v in picks.values()]==['official']
        assert not run(first,receipts=picks)[0]
        different=replace(first,sample=row('other',title=NEWS.replace('25','50')))
        assert run(different,receipts=picks)[0]
    assert run(first)[0]


def test_event_time_is_not_article_time():
    old=Input(row(),STAMP,event_at='2026-04-17T13:00:00Z')
    assert run(old)==({}, {'a':'outside_or_unknown_window'})
    assert run(replace(old,event_at=STAMP))[0]


def test_mixed_issuer_and_wire():
    t='Canada CPI YOY ACTUAL 2.8% (FORECAST 2.5%, PREVIOUS 2.7%)'
    s=row(title=t,provider='telegram_channels',source_kind='opinion')
    assert not run(Input(s,STAMP))[0]
    assert run(Input(replace(s,source_kind='headline_summary'),STAMP))[0]
    rating=row(title='Morgan Example raises Synthetic price target from $100 to $130',topic='analyst_update')
    assert evaluate([rating])['a']['disposition']=='specialist'
    assert evaluate([row(original_publisher='Yahoo Finance')])['a']['source']['publisher'] is None


def test_administration_vs_ruling():
    info='Eligible customers can file a claim by May 30.'
    notice=row(title='Cedar $15 million wage settlement',excerpt=info)
    assert not run(Input(notice,STAMP))[0]
    action=row(title='Court approves $15 million wage settlement',excerpt=info)
    assert run(Input(action,STAMP,event_at=STAMP))[0]
    assert not run(Input(action,STAMP,event_at='2025-07-07T11:00:00Z'))[0]


def test_routed_official_survey_is_not_overwritten_by_later_copy():
    title='US Manufacturing PMI Actual 52.1 (Forecast 51.5, Previous 51.0)'
    src=Input(row('original',title=title,provider='federal_reserve'),STAMP,release='survey')
    other=Input(row('later',title=title.replace('51.5','51.7'),published=END),END,release='survey')
    choices,_=run(other,src)
    pick,=choices.values()
    assert pick['forecast_source']=='original' and pick['topic']=='macro_news'
    assert not run(other,receipts=choices)[0]


def test_wire_adapter_requires_provenance_not_a_headline_suffix():
    from shadow_editorial import priority
    s=row('relay',NEWS+'|FJ',provider='telegram_channels',source_kind='telegram_post',
          original_publisher='Telegram @fixture',url='https://t.me/fixture/1')
    assert priority(Input(s,STAMP))==1
    assert priority(Input(replace(s,original_publisher=''),STAMP))==2
    assert priority(Input(replace(s,url='https://t.me.example.org/fixture/1'),STAMP))==2


@pytest.mark.parametrize('provider',['yahoo_priority','telegram_channels'])
@pytest.mark.parametrize('title',['Cedar reports quarterly earnings of $5 per share, up from $4 a year ago',
                                  'Cedar reports quarterly revenue of $5 billion versus $4 billion a year ago'])
def test_current_result_with_comparison(provider,title):
    s=row(title=title,provider=provider,source_kind='issuer_release')
    assert run(Input(s,STAMP,event_at=STAMP))[0]


@pytest.mark.parametrize('topic',['market_news','stock_news'])
def test_watch_metadata_not_exemption(topic):
    s=row(title='Court approves $25 million settlement: How to file a claim',
          watched=(('CDR','Cedar'),),topic=topic)
    assert not run(Input(s,STAMP))[0]


def test_older_action_vs_comparison():
    from shadow_editorial import classify
    assert classify(row(title='Cedar reported quarterly results a year ago'))['category']=='retrospective'
    assert not classify(row(title='Cedar reported quarterly earnings of $5 vs $2 a year ago'))['category']
