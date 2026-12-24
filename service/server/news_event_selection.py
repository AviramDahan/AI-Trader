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


_LOOKBACK = re.compile(
    r"\b(?:reinvested|reinvesting)\b.{0,80}\bdividends?\b|"
    r"^How (?:.{1,120}?\b(?:grew|increased|raised|cut|lost|fell|gained)\b.{0,80}?(?:%|\$))|"
    r"\b(?:raises?|hikes?|boosts?|cuts?) (?:its )?(?:quarterly )?dividend (?:by )?\d+(?:\.\d+)?%"
    r" (?:as|while|despite|even as|amid) ", re.I)
_DATED = re.compile(r"\b(?:20\d\d|Q[1-4]|today|yesterday|quarter ended|payable|ex-dividend|record date|"
                    r"announced|declared|effective|January|February|March|April|May|June|July|August|"
                    r"September|October|November|December|over (?:the )?(?:past |last )?\w+ (?:years?|months?|weeks?))\b", re.I)


_PERFORMANCE_RECAP = re.compile(
    r'\b(?:outperformed|underperformed)\b.{0,65}?\b(?:as|after|amid|despite|following|because)\b'
    r'.{0,80}?\b(?:value|revenues?|earnings|sales|margins?|profits?|bookings|growth|demand|returns?)\b'
    r'.{0,55}?\b(?:cross(?:es|ed)|exceed(?:s|ed)|surpass(?:es|ed)|hit|hits|grew|rose|fell|'
    r'dropped|declined|increased|decreased|reached|topped)\b', re.I)
_PERFORMANCE_PERIOD = re.compile(
    r'\b(?:(?:first|second|third|fourth|this|last|past|previous|prior) (?:quarter|month|week|year)|'
    r'year.to.date|YTD|[1-4]Q(?:\d{2,4})?|Q[1-4]\d{2,4}|(?:pre|after)[- ]market|'
    r'(?:Monday|Tuesday|Wednesday|Thursday|Friday))\b', re.I)


def unanchored_performance(title):
    """A headline about relative performance needs a measurement window."""
    return bool(_PERFORMANCE_RECAP.search(title) and not (_DATED.search(title) or _PERFORMANCE_PERIOD.search(title)))


def undated_completion(title, excerpt):
    return (not excerpt.strip() and not _DATED.search(title) and
            bool(re.search(r'\bcompleted\b.{1,100}\b(?:deployment|installation|expansion|rollout|project)\b',
                           title, re.I)))


def unanchored_recap(title):
    """A publication timestamp does not establish the date of a recalled event."""
    return bool(_LOOKBACK.search(title) and not _DATED.search(title))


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


_AUTHORIZATION = re.compile(
    rf"(?P<issuer>{_NAME}) (?i:(?:board (?:of directors )?)?(?:approves|authorizes|renews|reauthorizes) "
    r"(?:(?:a|its|the|new|additional|up to) )*(?:[$€£][\d,.]+ ?(?:billion|million|bn|m|b)? )?"
    r"(?:stock|share) (?:buyback|repurchase) program(?:me)?\.?)")


_CAPACITY = re.compile(
    rf"(?P<issuer>{_NAME}) (?i:(?:tops up|increases|expands) (?:its )?(?:stock|share) "
    r"(?:buyback|repurchase) (?:capacity|authorization) (?:to|by) (?:up to )?"
    r"[$€£][\d,.]+ ?(?:billion|million|bn|m|b)\.?)")


def authorized_buyback(title):
    match = _AUTHORIZATION.fullmatch(title.strip()) or _CAPACITY.fullmatch(title.strip())
    return bool(match and not _UNCERTAIN.search(match['issuer']))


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
