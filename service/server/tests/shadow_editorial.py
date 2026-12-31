"""Offline editorial ordering and exclusions. Never admit a held item."""
import re
from urllib.parse import urlsplit

_OFFICIAL = {'dol_eta','federal_reserve','ecb','bea','eia','bls','sec_edgar','ftc','doj','fda'}
_MIXED = {'yahoo_priority','scanner_yahoo','existing_market'}
_FORMATS = (
    ('affiliate', re.compile(
        r'\b(?:affiliate links?|sponsored (?:post|content)|paid promotion|'
        r'(?:we|the publisher) (?:may )?earn (?:a )?commission|promo code)\b',re.I)),
    ('claim_administration', re.compile(
        r'\b(?:file (?:a |your )?claim|claim (?:deadline|form|instructions)|'
        r'proof of claim|submit (?:your |a )?claim|how to (?:claim|apply for|collect)|'
        r'settlement (?:checks|payouts|eligibility)|opt[- ]out deadline)\b',re.I)),
    ('retrospective', re.compile(
        r'\b(?:(?:reported|announced|published|declared|closed|acquired) '
        r'(?:(?:its |the )?(?:quarterly |annual )?(?:results|earnings|deal|dividend|guidance) )?'
        r'(?:a|one|\d+) years? ago|'
        r'looking back|back in (?:19|20)\d\d|'
        r'(?:if (?:you|an investor) (?:had )?(?:bought|invested))|'
        r'(?:investors|shareholders) who reinvested|(?:raised|grew|increased|cut) '
        r'[^.!?]{0,48}\b(?:dividend|payout)s? [^.!?]{0,40}\bthis year while\b|'
        r'(?:stock|shares) (?:fell|rose|gained|lost) [^.!?]{1,45}between (?:19|20)\d\d and (?:19|20)\d\d)\b',re.I)),
    ('opinion', re.compile(
        r'^(?:opinion|commentary|column|analysis|investing ideas)\s*[:|]|'
        r'\b(?:should you (?:buy|sell)|still (?:looks|seems) (?:under|over)valued|'
        r'what i would pay|my investment thesis|best stocks to buy|why i (?:own|sold|bought))\b',re.I)),
)
_KINDS={'opinion':'opinion','analysis':'opinion','evergreen':'retrospective',
        'affiliate':'affiliate','sponsored':'affiliate','claim_administration':'claim_administration'}


def classify(sample):
    """Transport and publisher are different. A host or byline cannot verify a claim."""
    try:
        u=urlsplit(sample.url)
        host=u.hostname if u.scheme in ('https','http') and not u.username else ''
    except ValueError:
        host=''
    publisher=' '.join(sample.original_publisher.split())[:100]
    kind=sample.source_kind.casefold()
    source=('official' if sample.provider in _OFFICIAL else
            'wire' if sample.provider=='telegram_channels' else
            'aggregator' if sample.provider in _MIXED else 'other')
    if source=='aggregator' and publisher.casefold() in ('yahoo finance','yahoo'):
        publisher=''
    title=' '.join(sample.title.split())
    category=_KINDS.get(kind,'')
    for label,pattern in _FORMATS:
        if pattern.search(title):
            category=label
            break
    if not category and source=='aggregator':
        # Explicit publisher section/byline is evidence of format, not the
        # distributor host or an assumption about every article from a firm.
        if re.search(r'(?:^|[ |:—/-])(?:opinion|commentary|columns?)$',publisher,re.I):
            category='opinion'
        elif host and re.search(r'(?:^|/)(?:opinion|commentary|columns?)/',u.path,re.I):
            category='opinion'
        elif _FORMATS[0][1].search(sample.excerpt):
            category='affiliate'
        elif (_FORMATS[1][1].search(sample.excerpt)
              and not re.match(r'^(?:[A-Z][a-z]+ )?(?:court|judge) (?:approves|rejects|vacates|overturns) ',title,re.I)):
            category='claim_administration'
    return dict(transport=source, publisher=publisher or None, domain=host or None,
                kind=kind or None, category=category or None)


def apply_policy(sample, decision):
    meta=classify(sample)
    decision['source']=meta
    if (sample.topic not in {'market_news','stock_news'} or
            decision['disposition']=='specialist' or decision['reason']=='baseline_drift'):
        return
    if meta['category'] and decision['candidate']:
        # A new ruling or filing remains a separate eligible event. Never
        # promote an application notice merely because it names a dollar figure.
        decision.update(candidate=False,reason='editorial_'+meta['category'])


def priority(item):
    # Rank only matching evidence; no lane can cross an eligibility gate.
    source=classify(item.sample)
    if source['transport']=='official':
        return 0
    if (source['transport']=='wire' and source['kind']=='telegram_post'
            and source['domain']=='t.me' and (source['publisher'] or '').startswith('Telegram @')):
        # Only the existing adapter establishes wire provenance. A suffix
        # or a URL in a headline cannot authenticate the original publisher.
        return 1
    if source['publisher'] and source['kind'] in {'press_release','filing','issuer_release'}:
        return 1
    return 2
