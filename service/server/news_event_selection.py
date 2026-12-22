"""Narrow source-only decisions for public news, never trade evidence."""
import json
import re
from decimal import Decimal

_OPINION = re.compile(
    r"\b(?:I(?:['’]m| am) (?:buying|selling|avoiding|betting)|I (?:would|will|plan to) (?:buy|sell|avoid)|"
    r"investors? (?:want|prefer|should (?:own|buy|sell)) .{1,60} (?:over|instead of|rather than) |"
    r"(?:the|this|one) stock (?:I['’]m|you should|to buy) )", re.I)
_HIDDEN = re.compile(r"\b(?:one|this|an? unnamed|a single) (?:stock|holding|company)\b", re.I)
_PORTFOLIO = re.compile(r"\b(?:shares? of|portfolio|makes up|stake in|holdings? in)\b", re.I)
_BIO = re.compile(r"\b(?:billionaire|co-?founder|former CEO)\b.{1,64}?['’]s (?:firm|fund|office)\b", re.I)


def editorial_hold(title):
    if _HIDDEN.search(title) and _PORTFOLIO.search(title):
        return 'unnamed_portfolio_holding'
    if _OPINION.search(title):
        return 'public_quality_opinion_or_promotion'
    return ''


def sector_subject(title):
    # Industry projections often append a list of profiled companies.
    # Only consider the text preceding that list for issuer attribution.
    head = re.split(r',\s*(?:profiling|featuring|highlighting|including|covering)\s+',
                    title, maxsplit=1, flags=re.I)[0]
    if re.search(r'\b(?:market|industry) (?:forecast|outlook|size|projected|expected)\b', head, re.I):
        return head
    return title


def subject_text(title):
    title = sector_subject(title)
    # A biographical affiliation before the actual investment firm is not the asset.
    lead = _BIO.search(title)
    return title[lead.end():] if lead else title


_NAME = r"(?:[A-Z][\w&.'’-]*|[a-z][A-Z][\w&.'’-]*)(?: (?:[A-Z][\w&.'’-]*|of|and|the)){0,8}?"
_COMPLETION = re.compile(
    rf"(?P<issuer>{_NAME}) (?i:reports? transactions and completion of|completes?|announces? completion of) "
    r"(?i:(?:its |the )?(?:current )?(?:share|stock) (?:buyback|repurchase) program(?:me)?)\.?")
_DEAL = re.compile(
    rf"(?i:Update: )?(?P<buyer>{_NAME}) (?P<action>(?i:to acquire|to buy|agrees to acquire|agrees to buy|acquires)) "
    rf"(?P<asset>{_NAME})(?: (?i:from) (?P<seller>{_NAME}))?"
    r"(?:(?i: for| in) (?P<currency>[$€£])(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?P<scale>(?i: ?(?:billion|million|bn|mn|m|b)))?"
    r"(?P<terms>(?i: (?:a|per) share(?: in all-cash deal)?| in cash| in all-cash deal| deal))?)?")
_UNCERTAIN = re.compile(
    r"\b(?:plans?|expects?|seeks?|rumou?rs?|talks|may|might|could|not|never|proposal|proposes?|"
    r"reportedly|considering|expected|intends?|likely|potential|possible|how|why|should|wants?|"
    r"set|looking|poised|bid|best|stocks?|shares?|investors?|target price|denies|aims?)\b", re.I)


def buyback_issuer(title):
    match = _COMPLETION.fullmatch(title.strip())
    return match['issuer'] if match and not _UNCERTAIN.search(match['issuer']) else ''


def acquisition(title):
    title = title.strip().removesuffix('.')
    if len(title) > 300:
        return None
    match = _DEAL.fullmatch(title)
    if not match or _UNCERTAIN.search(' '.join(match[k] or '' for k in ('buyer','asset','seller'))):
        return None
    if not match['number'] and not match['seller'] and (
            'acquire' not in match['action'].lower() or len(match['asset']) < 3):
        return None
    return match


def deal_key(title, row):
    """Distinguish consideration, per-share terms, and reported stage."""
    match = acquisition(title)
    if not match:
        return None
    buyer = match['buyer'].casefold()
    try:
        tickers = json.loads(row.get('verified_tickers_json') or '[]')
    except (ValueError, TypeError):
        tickers = []
    if isinstance(tickers, list) and len(tickers) == 2 and all(isinstance(t, str) for t in tickers):
        buyer = (buyer.removesuffix(' financial'), tuple(sorted(tickers)))
    stage = match['action'].lower()
    amount = None
    if match['number']:
        scale = (match['scale'] or '').strip().lower()
        unit = 10**9 if scale.startswith('b') else 10**6 if scale else 1
        amount = (match['currency'], str((Decimal(match['number'].replace(',', '')) * unit).normalize()),
                  (match['terms'] or '').strip().lower().removesuffix('deal').strip())
    return (buyer, match['asset'].casefold(), (match['seller'] or '').casefold(),
            stage.replace('to buy', 'to acquire'), amount)
