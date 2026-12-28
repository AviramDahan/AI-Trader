"""Offline coverage for explicit, independently grounded analyst actions."""
import pytest

from news_multi_action import multi_action_title
from test_news_editorial_resilience import news


SOURCE = ('PepsiCo Downgraded, Coca-Cola Price Target Raised As Freedom Broker '
          'Plays Down Weight-Loss Drug Fears')


def test_analyst_public_copy(news, monkeypatch):
    import news_quality
    from news_hourly_digest import _route
    from news_analyst_presentation import analyst_headline, compact_parts
    monkeypatch.setenv('TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED', 'true')
    monkeypatch.setattr(news_quality, 'recent_events', lambda *a, **kw: [])
    monkeypatch.setattr(news_quality, 'news_call', lambda *a, **kw: pytest.fail('unexpected provider'))
    row = dict(id=1, ticker='PEP', scope='universe', provider='yahoo_priority',
               verified_tickers_json='["KO","PEP"]', title=SOURCE, publisher='Stocktwits', published_at='2026-12-28T18:03:41Z',
               source_kind='headline_metadata', headline_only=1,
               source_facts_json='{"source_excerpt":""}')
    draft = news_quality.translate_public_news(row, explain=True)
    assert _route(row, 'stock_news', draft['title_he']) == 'analyst_update'
    displayed = analyst_headline(SOURCE, draft['title_he'])
    assert compact_parts(displayed, draft['summary_he']) == [
        '📊 דירוג המניה של PepsiCo הורד ואילו מחיר היעד של Coca-Cola הועלה. '
        'Freedom Broker ממעיט בחשיבות החששות מתרופות לירידה במשקל']
    assert not draft['interpretation_he']


@pytest.mark.parametrize('source,fragments', [
    ('Nova Upgraded, Delta Price Target Cut', ('דירוג המניה של Nova הועלה', 'מחיר היעד של Delta הורד')),
    ('Delta Target Price Raised; Nova Downgraded', ('מחיר היעד של Delta הועלה', 'דירוג המניה של Nova הורד')),
    ('Alpha Bank Downgrades Nova, Raises Price Target on Delta',
     ('Alpha Bank:', 'דירוג המניה של Nova הורד', 'מחיר היעד של Delta הועלה')),
    ('Atlas Research Cuts Delta Price Target and Upgrades Nova',
     ('Atlas Research:', 'מחיר היעד של Delta הורד', 'דירוג המניה של Nova הועלה')),
    ('Nova upgraded, Metro Group price target lowered as Apex Research downplays tariff concerns',
     ('דירוג המניה של Nova הועלה', 'מחיר היעד של Metro Group הורד', 'Apex Research ממעיט בחשיבות החששות ממכסים')),
])
def test_pair_evidence(source, fragments):
    output = multi_action_title(source, source)
    assert output and all(part in output for part in fragments)


@pytest.mark.parametrize('source', [
    'Nova May Be Downgraded, Delta Price Target Raised',
    'Nova Not Downgraded, Delta Price Target Raised',
    'Nova Credit Rating Downgraded, Delta Price Target Raised',
    'Nova Downgraded, Nova Price Target Raised',
    'Nova Downgraded to Hold, Delta Price Target Raised',
    'Nova Downgraded, Delta Price Target Raised to $19',
    'Nova Downgraded, Delta Price Target Raised As Third Stock Crashes',
    'Nova Downgraded, Delta Price Target Raised, Apex Upgraded',
    'Nova Downgraded, Delta Price Target Raised?',
    'Alpha Bank Cuts Nova Price Target to $5 from $8',
])
def test_ambiguous_or_additional_facts_keep_normal_translation(source):
    assert multi_action_title(source) is None


def test_extra_body_preserved():
    assert multi_action_title(SOURCE, 'Other facts with explicit grades or values.') is None
