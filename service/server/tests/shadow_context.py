"""Complete, attributable source assertions. Offline admission only."""
import re
from functools import lru_cache
from datetime import datetime
from decimal import Decimal
from news_macro_routing import _COUNTRY
from news_copy import without_relay_credits

_PREFIX = re.compile(r'^(?:JUST IN: |BREAKING: )?(?:[🇦-🇿]{2} )?', re.I)
_UNCERTAIN = re.compile(
    r"\b(?:alleg\w*|potential|could|consider\w*|soon|if|not|unconfirmed|reportedly|denies|"
    r"may(?! \d)|might|would|plans?|possible|rumou?rs?|propos\w*|draft|expected|"
    r"previously|last|prior|yesterday|ago|recap|retract\w*|correction|report[s]? of|sources say)\b|[?;]", re.I)
_NAME = r"[A-Z][\w&.’'-]*(?: [A-Z][\w&.’'-]*){0,3}"
_DATE = r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2}(?:, 20\d\d)?'
_PATTERNS = {
    'weekly_assets': re.compile(
        rf"(?P<area>{_COUNTRY}) money[- ]market fund assets (?P<trend>up|down) \$(?P<size>\d{{1,8}}(?:\.\d{{1,6}})?) ?(?P<unit>b|m|bn|million|billion) "
        rf"for (?:the )?week ended (?P<ended>{_DATE}) - (?P<authority>{_NAME})", re.I),
    'sovereign_sale': re.compile(
        rf"{_COUNTRY}(?: Treasury)? to sell \$\d+(?:\.\d+)? (?:mln|bln|million|billion) "
        rf"[1-9]\d?[- ](?:week|month|year) (?:bills|notes|bonds) on (?P<sale>{_DATE}), "
        rf"to settle on (?P<settle>{_DATE})", re.I),
    'partnership_expansion': re.compile(
        rf"(?P<first>{_NAME}) and (?P<second>{_NAME}) (?:expand|extend) "
        rf"(?:their )?(?:[\w-]+ ){{1,5}}(?:partnership|joint venture|alliance) (?:to|into) {_NAME}"),
    'issuer_disclosure': re.compile(
        rf"{_NAME} (?:says|confirms|discloses) (?:that )?(?:a hacker|hackers|attackers) "
        r"(?:stole|accessed|extracted) [\w ’'-]{3,105} (?:in|during) a cyberattack"),
    'final_rule': re.compile(
        rf"{_COUNTRY} (?:Treasury|government|central bank|finance ministry) (?:officially )?"
        r"finalizes (?:the )?rules for [\w -]{5,90} under the [\w -]{2,48} Act",re.I),
    'court_order': re.compile(
        rf"(?:Federal|State) (?:judge|court) (?:blocks|halts) {_NAME}(?: and {_NAME})? "
        r"(?:stock|crypto|equity|commodity) (?:trading|perps|derivatives|contracts)(?: (?:days|weeks|months) after (?:launch|listing|approval))?"),
}


@lru_cache(maxsize=1)
def _jurisdictions():
    """Offline ISO names only. No inference from a person's or an issuer's name."""
    try:
        from pytz import country_names
        return frozenset(name.casefold() for name in country_names.values())
    except (ImportError, OSError):
        return frozenset()


# An explicit jurisdiction is necessary but not sufficient. Only a completed
# financial action with a separately named actor qualifies. Keep the original
# assertion, never infer enactment from an intention or impact from a headline.
_AREA = rf'(?:{_COUNTRY}|[A-Z][a-z]+(?: [A-Z][a-z]+){{0,3}})'
_FINANCE = (r'(?:crypto(?:currency)?|digital asset|banking|securities|insurance|'
            r'foreign exchange|consumer credit|capital|payments?)')
_LAW = re.compile(
    rf'(?P<office>President|Governor|Prime Minister) (?P<actor>{_NAME}) (?:officially )?'
    rf'signs (?:a )?law (?P<action>regulating|restricting|banning) '
    rf'(?P<subject>{_FINANCE}(?: markets?| trading| exchanges?| services?| lending)?) in (?P<area>{_AREA})')
_INCIDENT = re.compile(
    rf'(?:Major|Leading) (?P<area>{_AREA}) (?P<subject>bank|asset manager|brokerage|'
    rf'(?:wealth management|investment|insurance|payments?) (?:firm|company)) '
    rf"""(?P<opening>['“"‘])(?P<actor>{_NAME})(?P<closing>['”"’]) (?:is )?hit by (?:a )?(?P<action>cyberattack|ransomware attack)""")


def financial_context(title):
    if re.search(r'\b(?:will|once|report|former|ex|acting|fake|false|anonymous|unnamed|alleged|rumored)\b',
                 title, re.I):
        return None
    for kind, pattern in (('enacted_law', _LAW), ('financial_incident', _INCIDENT)):
        m = pattern.fullmatch(title)
        if not m:
            continue
        fields = m.groupdict()
        area = fields['area']
        if not re.fullmatch(_COUNTRY, area) and area.casefold() not in _jurisdictions():
            return None
        if kind == 'financial_incident':
            expected = {'“': '”', '‘': '’'}.get(fields['opening'], fields['opening'])
            if fields['closing'] != expected:
                return None
        if not re.search('[a-zA-Z]{2}', fields['actor']):
            return None
        fields['identity'] = tuple(fields.get(key, '').casefold()
                                   for key in ('area','office','actor','action','subject'))
        return kind, dict(assertion=title, **fields)
    return None


_SUPPLY = re.compile(
    rf"(?P<flow>Oil|Gas|Grain|Fuel) (?:export|import) operations through "
    rf"(?P<place>{_NAME})['’]s (?:southern |northern |eastern |western )?"
    r"(?:terminals|ports|pipelines) (?P<status>continue|resume|halt) despite "
    r"(?:attacks on (?:tankers|ships|shipping)|port closures|flooding)")
_EXTENSION = re.compile(
    rf"(?P<speaker>{_COUNTRY} (?:Treasury|Finance Ministry|Trade Ministry)['’]s {_NAME}): "
    rf"(?P<first>{_COUNTRY}) and (?P<second>{_COUNTRY}) have agreed to a "
    rf"(?P<term>[a-z]+|[1-9]\d?)-(?P<unit>month|year) extension of the (?P<agreement>{_NAME}) agreement")
_SUIT = re.compile(
    rf"(?P<plaintiff>[A-Z]{{2,8}}) sues (?P<subject>{_NAME}) for allegedly "
    r"(?P<claim>(?:deceiving|misleading|overcharging|defrauding) (?:investors|consumers|customers|parents)"
    r"(?: (?:about|over) [a-z-]+(?: [a-z-]+){0,5})?)")


def filing_evidence(s):
    """The suit is asserted. The underlying allegation remains unconfirmed."""
    if (s.provider != 'telegram_channels' or s.watched or s.topic != 'market_news'
            or s.excerpt.strip() not in ('', s.title) or len(s.title)>300):
        return None
    m = _SUIT.fullmatch(_PREFIX.sub('',s.title).removesuffix('.'))
    if not m or _UNCERTAIN.search(m['claim']) or m['subject'] == m['plaintiff']:
        return None
    return dict(m.groupdict(), status='lawsuit_reported_allegations_unproven', assertion=m[0])


def context_evidence(sample):
    if (sample.provider!='telegram_channels' or sample.topic!='market_news' or sample.watched
            or len(sample.excerpt)>=2000 or len(sample.title)>360):
        return None
    lines=sample.excerpt.strip().splitlines()
    if lines:
        if lines[0].strip()!=sample.title.strip():
            return None
        tail='\n'.join(lines[1:]).strip()
        # Only discard isolated credits. Never fetch them or treat a URL as proof.
        if tail and without_relay_credits(tail).strip() and not re.fullmatch(
                r'(?:Source:\s*\n)?(?:https://[^\s]+|@[a-zA-Z0-9_]{4,32})',tail,re.I):
            return None
    title=_PREFIX.sub('', ' '.join(sample.title.split())).removesuffix('|FJ').removesuffix('.')
    if _UNCERTAIN.search(title):
        return None
    if event := financial_context(title):
        return event
    if m := _SUPPLY.fullmatch(title):
        if m['place'].casefold() in _jurisdictions() or re.fullmatch(_COUNTRY, m['place']):
            return 'reported_supply_status', dict(assertion=title, **m.groupdict())
    if m := _EXTENSION.fullmatch(title):
        if (m['first'].casefold() != m['second'].casefold() and
                re.fullmatch(r'[1-9]\d?|one|two|three|four|five|six|seven|eight|nine|ten|twelve', m['term'])):
            return 'attributed_extension', dict(assertion=title, **m.groupdict())
    for kind, pattern in _PATTERNS.items():
        m=pattern.fullmatch(title)
        if not m:
            continue
        fields=m.groupdict()
        if 'first' in fields and fields['first'].casefold()==fields['second'].casefold():
            continue
        try:
            published = datetime.fromisoformat(sample.published.replace('Z', '+00:00')).date()
            dates = {}
            for field in ('ended','sale','settle'):
                if field in fields:
                    month,day,*year=fields[field].replace(',','').split()
                    fmt='%B' if len(month.rstrip('.'))>3 else '%b'
                    # A missing year is only used to check proximity across New Year.
                    # Do not insert the inferred year into the assertion.
                    years = year or range(published.year - 1, published.year + 2)
                    options = [datetime.strptime(f"{month.rstrip('.')} {day} {y}", fmt+' %d %Y').date()
                               for y in years]
                    dates[field] = min(options, key=lambda value: abs(value - published))
            if 'ended' in dates and not 0 <= (published - dates['ended']).days <= 7:
                return None
            if 'sale' in dates and not (published <= dates['sale'] <= dates['settle']
                                        and (dates['settle'] - published).days <= 31):
                return None
        except ValueError:
            return None
        if kind == 'weekly_assets':
            amount = Decimal(fields['size']) * (10**6 if fields['unit'].lower().startswith('m') else 10**9)
            if not amount:
                return None
            fields['identity'] = (fields['area'].lower().replace('.', ''), fields['trend'].lower(),
                                  str(amount.normalize()), dates['ended'].isoformat(), fields['authority'].casefold())
        return kind, dict(assertion=title, **fields)
    return None
