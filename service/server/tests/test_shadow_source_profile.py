"""Test only in-memory provider views and the isolated proposal entry point."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock

import pytest
import news_pipeline
from news_events.providers import DEFAULT_CONFIGS
from news_events.provider_config import resumed, suspended
from event_shadow import proposals
from shadow_batch import Input,Sample
from shadow_source_profile import plan, restriction, OPTIONAL, DISABLED, DEDICATED

NOW='2026-11-03T14:02:00Z'
START='2026-11-03T14:00:00Z'
OLD='2026-10-30T14:00:00Z'
TITLE='Cedar reports quarterly earnings of $5 per share'


def record(provider='yahoo_priority',title=TITLE,*,event=NOW,origin='',**kw):
    s=Sample('one','fixture',title,provider=provider,published=NOW,original_publisher='Cedar Wire')
    return Input(replace(s,**kw),NOW,event,verified_origin=origin)


def run(*rows,**kw):
    return proposals(rows,cutoff=START,as_of=NOW,source_profile=True,**kw)


def test_plan_preserves_default_and_rolls_back_without_requests():
    assert {c.provider_id for c in DEFAULT_CONFIGS}==OPTIONAL
    configs=tuple(replace(c,enabled=c.provider_id!='tipranks') for c in DEFAULT_CONFIGS)
    actual=dict(news_pipeline.PROVIDERS)
    original={k:Mock(side_effect=AssertionError) for k in actual}
    prior={'status':'rate_limited','checkpoint':{'cursor':123},'terminal':False,
           'next_at':NOW,'recovery_consumed':True}
    states={name:deepcopy(prior) for name in DISABLED}
    states['tipranks']=suspended(prior,'rights_missing')
    frozen=deepcopy(states)
    assert plan(original,configs,states)==(original,configs,frozen)
    routes,flags,visible=plan(original,iter(configs),states,enabled=True)
    assert set(routes)==set(actual)-{'global_voices'}
    assert {'telegram_channels','yahoo_priority','existing_market','sec_edgar','federal_reserve',
            'bls','bea','ecb','eia','fda','ftc','doj'} <= routes.keys()
    assert len(flags)==5 and not any(c.enabled for c in flags)
    for name in DISABLED:
        assert visible[name]['status']=='disabled'
        assert resumed(visible[name])==prior
    assert visible['tipranks']==states['tipranks']
    assert plan(original,configs,visible,enabled=True)[2]==visible
    assert plan(original,configs,states)==(original,configs,frozen)
    assert news_pipeline.PROVIDERS==actual
    assert not any(fn.called for fn in original.values())


@pytest.mark.parametrize('pid',sorted(DISABLED))
def test_optional_not_considered_even_for_macro(pid):
    x=record(pid,'US Manufacturing PMI Actual 52.1 (Forecast 51.5, Previous 51.0)')
    assert run(x)==({}, {'one':'profile_disabled'})


def test_default_and_verified_only():
    unknown=record()
    assert proposals([unknown],cutoff=START,as_of=NOW)[0]
    assert run(unknown)[1]['one']=='profile_unverified_company_event'
    allowed=record(origin='issuer')
    assert run(allowed)[0]
    assert not run(record(origin='issuer',event=''))[0]
    assert not run(record(origin='issuer',event=OLD))[0]
    assert not run(record(origin='issuer',original_publisher='Yahoo Finance'))[0]
    assert not run(record(origin='issuer',source_kind='opinion'))[0]
    assert not run(record(origin='issuer',url='https://finance.yahoo.com/opinion/notice'))[0]
    assert not run(record('existing_market',event=OLD,origin='bea'))[0]
    assert not run(record('existing_market',origin='issuer'))[0]
    assert run(record('existing_market','Federal Reserve cuts rates by 25 basis points',origin='federal_reserve'))[0]


def test_verified_syndication_is_not_direct_connector():
    x=record(source_kind='verified_wire_release',original_publisher='PR Newswire',
             url='https://finance.yahoo.com/news/release.html',
             excerpt='Cedar reports quarterly earnings of $5 per share on sales of $5 billion.')
    assert restriction(x) is None
    assert restriction(replace(x,sample=replace(x.sample,url='https://finance.yahoo.com.invalid/news/release')))
    assert restriction(replace(x,event_at=''))


@pytest.mark.parametrize('topic',['analyst_update','watchlist_news','position_news','company_report'])
def test_other_audiences_untouched(topic):
    x=record(topic=topic)
    assert run(x)==proposals([x],cutoff=START,as_of=NOW)


@pytest.mark.parametrize('kind',sorted(DEDICATED))
def test_dedicated_channel_is_not_reclassified(kind):
    x=record('telegram_channels',source_kind=kind)
    assert restriction(x) is None
    assert run(x)==proposals([x],cutoff=START,as_of=NOW)


@pytest.mark.parametrize('publisher',['Telegram @Nikkei','Telegram @TechCrunch','Telegram @MarketWire'])
def test_ordinary_news_requires_evidence(publisher):
    news=record('telegram_channels','Canada Manufacturing PMI Actual 52.1 (Forecast 51.5, Previous 51.0)',
                original_publisher=publisher)
    choices,_=run(news)
    assert next(iter(choices.values()))['topic']=='macro_news'
    assert not run(news,receipts=choices)[0]
    assert not run(record('telegram_channels','Opinion: why I sold Cedar',original_publisher=publisher))[0]
    assert not run(record('telegram_channels',TITLE,original_publisher=publisher,event=OLD))[0]


def test_exclusions_do_not_hide_batch_errors():
    with pytest.raises(ValueError):
        run(record('investing'),record('investing'))
