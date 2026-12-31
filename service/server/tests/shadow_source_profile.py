"""Opt-in, offline news profile. No configuration, collection or publication IO.

Project only onto the authorized provider set. Never call configured()/collect():
their license checks, credentials and state belong to the production controller.
"""
from copy import deepcopy
from dataclasses import replace
from itertools import islice

from news_events.provider_config import suspended
from news_events.yahoo_press_release import HOST, SOURCE_KIND, WIRES
from shadow_batch import MAX_BATCH, instant
from shadow_editorial import classify, _OFFICIAL

OPTIONAL = frozenset({'prnewswire','globenewswire','investing','benzinga','tipranks'})
DISABLED = OPTIONAL | {'global_voices'}
PUBLIC = {'market_news','stock_news','macro_news'}
DEDICATED = {'trump_truth_relay_v1','trump_telegram_channel_v1'}


def plan(collectors, configs, states, *, enabled=False):
    """Pure projection from the original snapshots, never a state transaction.

    Caller owns those snapshots. To roll back re-project original inputs with
    enabled=False, including providers already disabled for unrelated reasons.
    """
    skipped = DISABLED if enabled else frozenset()
    configs = tuple(configs)
    projected = deepcopy(states)
    for name in skipped.intersection(set(collectors) | {cfg.provider_id for cfg in configs}):
        prior = projected.get(name, {})
        if prior.get('status') != 'disabled':
            projected[name] = suspended(prior, 'shadow_news_profile')
    return ({name:fn for name,fn in collectors.items() if name not in skipped},
            tuple(replace(cfg,enabled=False) if cfg.provider_id in skipped else cfg
                  for cfg in configs),projected)


def restriction(item):
    """Narrow evidence, never grant admission. Time and ordinary gates still apply."""
    s=item.sample
    if s.topic not in PUBLIC:
        return None
    if s.provider in DISABLED:
        return 'profile_disabled'
    if s.provider in _OFFICIAL:
        return None
    meta=classify(s)
    if s.provider=='telegram_channels' and s.source_kind in DEDICATED:
        return None
    if meta['category']:
        return 'profile_'+meta['category']
    if s.provider=='telegram_channels':
        # Ordinary wire reports still have to pass existing materiality checks.
        return None
    if s.provider not in ('existing_market','yahoo_priority','scanner_yahoo'):
        return 'profile_unclassified_transport'
    # event_at is a separately verified upstream event timestamp, not the
    # snapshot creation date or the aggregator's publication timestamp.
    if not instant(item.event_at) or not meta['publisher']:
        return 'profile_unverified_origin_or_event_time'
    if s.provider=='existing_market':
        return None if item.verified_origin in _OFFICIAL else 'profile_snapshot_only'
    if (s.provider=='yahoo_priority' and s.source_kind==SOURCE_KIND
            and meta['domain']==HOST and meta['publisher'].casefold() in WIRES
            and s.excerpt.strip() and s.excerpt.strip()!=s.title.strip()):
        return None
    if item.verified_origin not in ('issuer','analyst','wire'):
        return 'profile_unverified_company_event'
    return None


def filter_snapshot(inputs):
    """Split before eligibility and multi-event parsing, with unchanged batch limits."""
    rows=list(islice(inputs,MAX_BATCH+1))
    if len(rows)>MAX_BATCH or len({i.sample.key for i in rows})!=len(rows):
        raise ValueError('oversize batch or duplicate key')
    accepted=[]
    held={}
    for item in rows:
        if reason:=restriction(item):
            held[item.sample.key]=reason
        else:
            accepted.append(item)
    return accepted,held
