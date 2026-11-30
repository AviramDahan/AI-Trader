"""Source facts required for the public watchlist and general Telegram topics."""
import re

from news_macro_bulletins import releases
from news_report_routing import has_reported_results


_OPINION = re.compile(
    r"\?|\b(?:here['’]s why|why .{0,55}(?:stock|shares)|what investors need to know|"
    r"investors (?:should|need to)|market opportunities and strategies)\b", re.I)
_PROJECTION = re.compile(
    r'\b(?:may|might|could|weighs?|considers?|expected to|expects?|nowcast|'
    r'forecasts? to|explores?|potentially|sees? .{0,40} (?:rising|falling))\b', re.I)

_COMPANY_ACTION = re.compile(
    r'\b(?:announces?|reports?|confirms?|discloses?|faces?|tightens?|expands?|lifts?|imposes?)\b'
    r'.{0,70}\b(?:acquisition|merger|bankruptcy|default|restructuring|layoffs?|data breach|'
    r'(?:export|(?:U\.?S\.? )?)restrictions? on.{0,38}(?:chips?|exports?|AI access)|'
    r'export (?:restrictions?|curbs?|controls?|bans?)|shipment halt|production halt|recall)\b|'
    r'\b(?:raises?|cuts?|lowers?|withdraws?|reaffirms?|suspends?)\b.{0,45}\b'
    r'(?:guidance|(?:revenue|profit|sales|earnings) (?:outlook|forecast)|dividend|buyback)\b|'
    r'\b(?:cancels?|terminates?)\b.{0,85}\b(?:contract|orders?)\b|'
    r'\b(?:opens?|launches?|files?)\b.{0,50}\b(?:formal investigation|antitrust (?:suit|probe)|'
    r'criminal charges|bankruptcy|patent infringement suit)\b|'
    r'\b(?:appoints?|replaces?|fires?|removes?|names?)\b.{0,65}\b(?:CEO|chief executive)\b|'
    r'\b(?:CEO|chief executive)\b.{0,55}\b(?:resigns?|steps down|was ousted)\b|'
    r'\bformed\b.{0,60}\bexport control committee\b', re.I)
_ISSUER_REGULATORY = re.compile(
    r'\b(?:FDA|DOJ|FTC|SEC|EU|European Commission|U\.?S\.?|court|regulator)\b.{0,75}\b'
    r'(?:approves?|approved|blocks?|blocked|rejects?|rejected|sues?|sued|fines?|fined|'
    r'charges?|charged|imposes?|lifts?|expands?|removes?|blacklists?)\b.{0,110}\b'
    r'(?:merger|acquisition|export|sanctions?|antitrust|fine|drug|clinical|chips?|ban|licen[cs]e)\b', re.I)
_MAJOR_CONTRACT = re.compile(
    r'\b(?:signs?|wins?|secures?|awarded)\b.{0,120}\b(?:contract|orders?)\b', re.I)
_CONTRACT_SCALE = re.compile(
    r'(?:[$€£]\s*\d[\d,.]*\s*(?:million|billion|mn|bn)|'
    r'\b(?:multi[- ]?year|long[- ]term|(?:exclusive|government)\s+contract)\b)', re.I)
_SIGNED_SUPPLY_PARTNERSHIP = re.compile(
    r'(?i:\b(?:signs?|signed|enters?|entered)\s+(?:into\s+)?'
    r'(?P<terms>(?:[^;:.\n]|\.(?=\d)){0,90}?)\b(?:partnership|pact)\s+with\s+)'
    r"(?P<partner>[A-Z][\w.&'’-]*(?:\s+[A-Z][\w.&'’-]*){0,6})"
    r'(?i:\s+to\s+(?:supply|deliver|purchase|provide)\s+'
    r'[^;.!?\n]{1,115})',
)
_PARTNERSHIP_UNCONFIRMED = re.compile(
    r'\b(?:non[- ]?binding|preliminary|proposed|potential|rumou?rs?|reportedly|'
    r'to\s+(?:sign|enter)|(?:not|never)\s+(?:signed?|entered?)|'
    r'in talks|memorandum of understanding|MOU)\b', re.I)
_PARTNERSHIP_INDIRECT_ACTOR = re.compile(
    r'\b(?:supplier|competitor|rival|customer|affiliate|backed|after|amid|following)\b', re.I)
_SHIPMENT_HALT = re.compile(r'\b(?:shipment|production|deliveries)\b.{0,20}\b(?:halt|suspend)\w*\b', re.I)
_RESTRICTION_ACTION = re.compile(r'\b(?:tightens?|expands?|imposes?)\b.{0,55}\brestrictions?\b', re.I)
_CLINICAL_OUTCOME = re.compile(
    r'\b(?:phase\s+[1-3]|late[- ]stage)\b.{0,45}\b(?:trial|study)\b.{0,40}\b'
    r'(?:meets?|met|miss(?:es|ed)?|fails? to meet|failed to meet)\b.{0,35}\b'
    r'(?:primary|co-primary) endpoints?\b', re.I)
_BUSINESS_IMPACT = re.compile(
    r'\b(?:halts?|suspends?|cancel|block|orders?|purchases?|buys?|paid|invest(?:s|ed)?|'
    r'restrictions?|blacklists?|shipment halt|agreement|contract)\b', re.I)
_MARKET_RECAP = re.compile(
    r'\b(?:futures settle|(?:S&P ?500|Nasdaq|Dow) (?:cut losses|extends? gains?|trades? lower)|'
    r'FX options expiries|MOC imbalance|MOO imbalance|fear & greed|schedule for.{0,55}rate)\b', re.I)
_CENTRAL_BANK = re.compile(
    r'\b(?:Federal Reserve|Fed|FOMC|ECB|BOE|BOJ|BoC|Bank of Canada|Bank of Japan|'
    r'Bank of England|RBA|RBNZ|central bank)\b.{0,80}\b'
    r'(?:cuts?|cut|raises?|raised|holds?|held|keeps?|leaves?|maintains?|hikes?|lowers?|'
    r'ends?|starts?)\b.{0,55}\b(?:rates?|basis points|bps|asset purchases|bond purchases|QE|QT)\b', re.I)
_MACRO_RELEASE = re.compile(
    r'\b(?:CPI|PPI|PCE|GDP|inflation|payrolls?|unemployment|jobless claims|'
    r'retail sales|industrial production|PMI|ISM|consumer confidence|crude (?:oil )?inventor(?:y|ies))\b'
    r'.{0,65}(?:\b(?:actual|rises?|rose|falls?|fell|surges?|drops?|declines?|increases?|'
    r'grew|shrinks?|expands?|contracts?)\b.{0,30}[-+]?\d|\s*:\s*[-+]?\d|\d+(?:\.\d+)?\s*%)', re.I)
_MARKET_POLICY = re.compile(
    r'\b(?:announces?|imposes?|enacts?|extends?|raises?|lowers?|suspends?|'
    r'lifts?|removes?|signs?|adopts?|approves?|blocks?)\b.{0,75}\b'
    r'(?:tariffs?|sanctions?|export (?:ban|controls?|restrictions?)|trade agreement|'
    r'federal budget|stimulus package|economic embargo)\b|'
    r'\b(?:Strait of Hormuz|Suez Canal|Red Sea|Panama Canal)\b.{0,65}\b'
    r'(?:closes?|closed|reopens?|reopened|blocked|shuts?)\b|'
    r'\b(?:closes?|closed|reopens?|reopened|blocks?|shuts?)\b.{0,65}\b'
    r'(?:Strait of Hormuz|Suez Canal|Red Sea shipping|Panama Canal)\b|'
    r'\b(?:triggers?|triggered|trips?|tripped)\b.{0,35}\bcircuit breaker\b', re.I)


_TARIFF_PROPOSAL = re.compile(
    r'\b(?:USTR|U\.?S\.? Trade Representative|Trump administration)\b.{0,45}\b'
    r'(?:proposes?|proposed|publishes? (?:a )?proposal for)\b.{0,90}\btariffs?\b', re.I)
_TARIFF_SCOPE = re.compile(
    r'\b(?:\d{1,3}%|\d{1,2} (?:major )?trading partners?|after (?:a )?trade probe|'
    r'section 301|for (?:the )?European Union|on (?:Chinese|EU) (?:goods|imports))\b', re.I)
_SHIPPING_REPORT = re.compile(
    r'^(?:(?:JUST IN|BREAKING)\s*:\s*)?(?:UKMTO|United Kingdom Maritime Trade Operations)\b\s*[:–-]?\s*'
    r'.{0,65}\b(?:tanker|cargo ship|commercial vessel|bulk carrier)\b'
    r'.{0,35}\b(?:struck|hit|damaged|attacked|seized)\b.{0,70}\b'
    r'(?:Hormuz|Red Sea|Suez|Bab el[- ]Mandeb)\b', re.I)

_RECESSION_CLAIM = re.compile(r'\btechnical recession\b', re.I)
_RECESSION_EVIDENCE = re.compile(
    r'\b(?:two consecutive quarters of (?:GDP )?contraction|GDP contracts? for (?:a )?second consecutive quarter)\b',
    re.I,
)
_COUNTRY_GDP_RELEASE = re.compile(
    r'^(?:(?:JUST IN|BREAKING):?\s*)?(?:[\U0001F1E6-\U0001F1FF]{2}\s*)?'
    r"(?:India|China|Japan|Germany|France|Canada|Australia|Brazil|Mexico|South Korea|"
    r"United States|U\.?S\.?|United Kingdom|U\.?K\.?|Eurozone)(?:['’]s)?\s+(?:economy|GDP)\s+"
    r'(?:grows?|grew|expands?|expanded|contracts?|contracted|shrank|shrinks?)\s+'
    r'\d{1,3}(?:\.\d+)?%\s+(?:in\s+)?(?:Q[1-4]|the (?:first|second|third|fourth) quarter)\b', re.I)
_REGIONAL_FED_ACTUAL = re.compile(
    r'^(?:(?:JUST IN|BREAKING):?\s*)?(?:Dallas|Richmond|Philadelphia|New York|Kansas City) Fed '
    r'(?:MFG\.? BUS\.? INDEX|manufacturing (?:business |activity )?(?:index|survey))\s+'
    r'actual\s*:?\s*[+-]?\d{1,3}(?:\.\d+)?(?=\s|$|[),])', re.I)
_PROPOSAL_HE = re.compile(r'מציע|מציעה|מציעים|הציע|הציעה|הצעת|הצעה|מוצע')


def tariff_proposal(title):
    return bool(_TARIFF_PROPOSAL.search(title or '') and _TARIFF_SCOPE.search(title or ''))


def proposed_status_preserved(title, translated):
    return not tariff_proposal(title) or bool(_PROPOSAL_HE.search(translated or ''))


def _confirmed_supply_partnership(clause, subject):
    match = _SIGNED_SUPPLY_PARTNERSHIP.search(clause)
    if not match or _PARTNERSHIP_UNCONFIRMED.search(clause) or not _CONTRACT_SCALE.search(match['terms']):
        return False
    actor = clause[:match.start()]
    return subject(match['partner']) or (subject(actor) and not _PARTNERSHIP_INDIRECT_ACTOR.search(actor))


def watchlist_has_material_fact(title, *, subject, named_event, direct_consequence):
    """Require a concrete business development in the original headline."""
    if _OPINION.search(title):
        return False
    if named_event:
        return True
    earnings_clauses = re.split(r'\b(?:as|after|despite)\b', title, flags=re.I)
    if any(subject(clause) and has_reported_results(clause) for clause in earnings_clauses):
        return True
    for clause in re.split(r';|\b(?:but|while)\b', title, flags=re.I):
        if _PROJECTION.search(clause):
            continue
        company = _COMPANY_ACTION.search(clause)
        regulator = _ISSUER_REGULATORY.search(clause)
        contract = _MAJOR_CONTRACT.search(clause)
        clinical = _CLINICAL_OUTCOME.search(clause)
        if clinical and subject(clause[:clinical.start()]):
            return True
        if contract and subject(clause[:contract.start()]) and _CONTRACT_SCALE.search(clause[contract.start():]):
            return True
        if _confirmed_supply_partnership(clause, subject):
            return True
        restriction = _RESTRICTION_ACTION.search(clause)
        if restriction and subject(clause[:restriction.start()]) and _SHIPMENT_HALT.search(clause):
            return True
        if company and subject(clause[:company.start()]):
            return True
        if regulator and subject(clause[regulator.start():]):
            return True
        if direct_consequence and _BUSINESS_IMPACT.search(clause):
            return True
    return bool(subject(title) and re.search(r'\bsmuggl\w*\b', title, re.I)
                and re.search(r'\b(?:chips?|gpus?|accelerators?)\b', title, re.I)
                and re.search(r'\b(?:found|seized|intercepted|documented)\b', title, re.I))


def market_has_material_fact(title, excerpt):
    """A broad macro release, economic decision or market disruption."""
    title = ' '.join(str(title or '').split())[:1000]
    if _OPINION.search(title) or (_RECESSION_CLAIM.search(title) and not _RECESSION_EVIDENCE.search(title)):
        return False
    if releases(title, excerpt):
        return True
    if _REGIONAL_FED_ACTUAL.search(title):
        return True
    if (_COUNTRY_GDP_RELEASE.search(title) and not _PROJECTION.search(title)
            and not re.search(r'\b(?:if|under (?:the|a) .{0,40}scenario|forecast scenario)\b', title, re.I)):
        return True
    factual_headline = re.split(r'\bif\b', title, maxsplit=1, flags=re.I)[0]
    shipping = _SHIPPING_REPORT.search(factual_headline)
    if shipping and not _PROJECTION.search(shipping[0]):
        return True
    for clause in re.split(r';|\b(?:but|while|after|as)\b', factual_headline, flags=re.I):
        if _MARKET_RECAP.search(clause):
            continue
        claim = clause.split('(', 1)[0]
        if (re.search(r'\b(?:forecasts?|predictions?|polls?|previews?)\b', claim, re.I)
                and not re.search(r'\bactual\b', claim, re.I)):
            continue
        if not _PROJECTION.search(clause) and any(
                pattern.search(clause) for pattern in (_CENTRAL_BANK, _MACRO_RELEASE, _MARKET_POLICY, _RECESSION_EVIDENCE)):
            return True
        if not _PROJECTION.search(clause) and tariff_proposal(clause):
            return True
    return False
