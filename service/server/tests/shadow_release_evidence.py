"""Isolated material release evidence. No IO, timing overrides or dispatch."""
from datetime import date
from calendar import month_name
from decimal import Decimal
import re

from news_macro_routing import _COUNTRY
from news_macro_identity import _REGION

_BANKS = {'federal_reserve','ecb'}
_RULE = re.compile(
    r'(?P<authority>[A-Z][\w .&,–-]{1,85}?) '
    r'(?P<action>issues? final rules?|adopts? final rules?|finalizes? rules?|approves? final rules?) '
    r'(?P<scope>[\w ®,’\x27.-]{8,210})')
_SYSTEM = re.compile(r'\b(?:regulatory capital|capital requirements?|liquidity|banks?|credit unions?|'
                     r'payment systems?|interest rates?|banking (?:system|sector)|capital buffers?|deposit insurance|bank capital)\b',re.I)
_STRATEGY = re.compile(
    r"(?P<authority>[A-Z][\w .-]{1,64}) (?P<action>adopts|updates|revises) "
    r"(?:its )?(?P<policy>(?:macroprudential|monetary|financial stability) policy "
    r"(?:framework|strategy)) (?P<scope>(?:for|on|to|covering) [\w ’'-]{5,145})\.?")
_POLICY = re.compile(
    r'(?P<authority>[A-Z][A-Za-z &.-]{1,85}?) (?:issues?|releases?|publishes?) '
    r'(?P<document>(?:[A-Z]{2,8}|monetary policy) statement|'
    r'(?:monetary policy decisions|economic projections)(?: from the (?P<meeting>[A-Za-z0-9 ,–-]{5,50}) meeting)?)\.?')
_MEETING = re.compile(r'([A-Z][a-z]+) (\d{1,2})(?:[-–](\d{1,2}))?(?:,? (20\d\d))?(?: [A-Z]{2,8})?')


def _meeting_valid(raw, published):
    if not raw:
        return True
    m=_MEETING.fullmatch(raw)
    if not m:
        return False
    try:
        month=list(month_name).index(m[1])
        # Without a year validate only a plausible current-year calendar
        # interval. Do not emit a guessed date or roll forward to next year.
        first=date(int(m[4] or published.year),month,int(m[2]))
        end=first.replace(day=int(m[3] or m[2]))
    except ValueError:
        return False
    return first<=end<=published and end.year==published.year
_COURT = re.compile(
    r'(?P<court>(?:[A-Z][\w.]+ ){1,4}(?:court|Court|tribunal)) '
    r'(?P<ruling>blocks|upholds|overturns|vacates|strikes down|approves) '
    r'(?P<subject>[A-Z][\w &’\'.-]{1,80} (?:merger|acquisition|antitrust fine|tariff|'
    r'export ban|injunction|trading ban)(?: (?:with|of|against|on) [A-Z][\w &.-]{1,60})?)\.?')
_UNCERTAIN = re.compile(
    r'\b(?:why|opinion|preview|analysis|would|could|might|may|expected|reportedly|plans?|'
    r'blocked from|drops?|overturned|reversed|possible|unconfirmed|propos\w*|seeks?|draft|consultation|comment|if|not|no|denies|never|revisits?|'
    r'recap|previously|last|ago|yesterday|clarifies?|rumou?rs?|correction|withdrawn|'
    r'alleged|unchanged|old|delayed|postponed)\b|[?;]',re.I)
_DAY = r'20\d\d-\d\d-\d\d'
# A numeric obligation is only actionable with all roles supplied. Never infer
# the payment from the percentage alone or replace its base with revenue.
_SHARE = re.compile(
    rf'(?P<authority>[A-Z][\w .-]{{2,65}}) (?P<action>promulgates|enacts|amends) '
    rf'(?P<rule>[A-Z][\w./-]{{1,24}}) on (?P<announced>{_DAY}), effective (?P<effective>{_DAY}): '
    r'(?P<scope>(?:designated|licensed|eligible) [a-z -]{3,45}) must pay '
    r'(?:the )?(?:positive difference|shortfall) between (?P<share>\d{1,3}(?:\.\d+)?)% of '
    r'(?P<base>defined [a-z -]{2,48}) and (?P<offset>existing (?:state receipts|royalties|tax payments))\.?')


def legal_evidence(s,published):
    if (s.topic!='market_news' or s.watched or not published or len(s.title)>360 or
            s.provider not in _BANKS|{'ftc','bbc_business','telegram_channels'}):
        return None
    title=' '.join(s.title.split())
    # Do not ignore a conflicting excerpt or carry a condition into a different claim.
    if ' '.join(s.excerpt.split()) not in ('',title) or _UNCERTAIN.search(title):
        return None
    if match:=_SHARE.fullmatch(title):
        try:
            announced=date.fromisoformat(match['announced'])
            effective=date.fromisoformat(match['effective'])
        except ValueError:
            return None
        if not (announced==published.date() and effective>=announced and 0<Decimal(match['share'])<=100):
            return None
        return 'scoped_obligation',dict(assertion=title,**match.groupdict())
    if re.search(r'\d|%|\$|\b(?:effective|until|except|unless|since|despite|after|before)\b',title,re.I):
        # Meeting dates identify documents, never the date of publication.
        if not (s.provider in _BANKS and _POLICY.fullmatch(title)):
            return None
    if m:=_COURT.fullmatch(title):
        return 'legal_ruling',dict(assertion=title,**m.groupdict())
    if s.provider in _BANKS:
        # Formal institutional decisions, never personal speeches or projections
        # inferred from a standalone number. Preserve the entire qualified scope.
        if (m:=_STRATEGY.fullmatch(title)) and _SYSTEM.search(m['scope']):
            if re.fullmatch(r'(?:ECB|Federal Reserve(?: Board)?|(?:[A-Z][a-z]+ ){1,4}Bank(?: of [A-Z][a-z]+)?)',
                            m['authority']):
                return 'official_strategy_update', dict(assertion=title,**m.groupdict())
        if m:=_POLICY.fullmatch(title):
            if not re.search(r'\b(?:bank|reserve|committee|council|board|ECB)\b',m['authority'],re.I):
                return None
            if not _meeting_valid(m['meeting'],published.date()):
                return None
            return 'official_policy_document',dict(assertion=title,**m.groupdict())
        if (m:=_RULE.fullmatch(title)) and _SYSTEM.search(m['scope']):
            return 'final_systemic_rule',dict(assertion=title,**m.groupdict())
    return None


_PMI = re.compile(
    rf'(?P<country>{_COUNTRY}) (?:(?P<source>NBS|S&P Global|official) )?'
    r'(?:(?P<stage>flash|final|preliminary) )?'
    r'(?P<series>manufacturing|non[- ]?manufacturing|services|composite) PMI'
    r'(?:\s*:\s*| )(?:actual )?(?P<actual>\d{1,3}(?:\.\d+)?)'
    r'(?: \((?:(?:forecast|estimate) (?P<forecast>[\d.]+), )?(?:previous|prior) (?P<previous>[\d.]+)\)'
    r'| vs (?P<prior>[\d.]+) (?:previous|prior))?(?: \$MACRO)?(?:\|FJ)?',re.I)


def pmi_print(line):
    m=_PMI.fullmatch(line)
    if not m:
        return None
    raw=(m['actual'],m['previous'] or m['prior'],m['forecast'])
    if any(x and (not re.fullmatch(r'\d{1,3}(?:\.\d{1,4})?',x) or Decimal(x)>100) for x in raw):
        return None
    country=m['country'].casefold()
    series=re.sub('[- ]','',m['series'].lower())
    source=(m['source'] or '').casefold()
    # National bureau releases and their official label identify the same
    # survey. Do not merge private or unattributed surveys into it.
    key=('pmi',_REGION.get(country,country),'official' if source=='nbs' else source,(m['stage'] or '').casefold(),series)
    return key,'index',tuple(Decimal(x) if x else None for x in raw)
