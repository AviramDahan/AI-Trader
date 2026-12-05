"""Recognize source facts whose context can affect an editorial decision."""
import re
from typing import NamedTuple


class EventFact(NamedTuple):
    kind: str
    status: str
    passage: str


_QUARTER = r'(?:Q[1-4]|[1-4]Q|(?:first|second|third|fourth)[- ]quarter)'
_MONTHS = (
    'jan feb mar apr may jun jul aug sep oct nov dec',
    'january february march april may june july august september october november december',
)
_MONTH = '|'.join(name for group in reversed(_MONTHS) for name in group.split())
_EARNINGS_LABEL = re.compile(
    rf'\b{_QUARTER}(?:\s+(?:FY\s*)?20\d{{2}})?\s+(?:financial\s+)?'
    r'(?:earnings(?:\s+results)?|results)\s*:?\s*$', re.I)
_MONTHLY_SALES_LABEL = re.compile(rf'\b(?P<month>{_MONTH})\.?\s+(?:net\s+)?sales results\s*:?\s*$', re.I)
_NOT_A_RELEASE = re.compile(
    r'\b(?:preview|transcript|to announce|will report|expected to|forecast|'
    r'prior|previous|fake|denies|denied|hypothetical|repost)\b', re.I)
_BRIEF_METRIC = re.compile(
    r'^\s*(?:(?:adj\.?|adjusted|reported|non-GAAP|GAAP)\s+)?'
    r'(?P<metric>EPS|earnings per share|revenue|rev\.?|net sales|sales)\s*:?\s*'
    r'(?:US)?[$€£]\s*[−+-]?\d+(?:,\d{3})*(?:\.\d+)?'
    r'(?:\s*(?:bn|mn|[BM]\b|million|billion))?', re.I)
_METRIC_PREVIEW = re.compile(r'^\s*(?:previous|prior|consensus|forecast|expect(?:ed|ations?)|est\.?)\b', re.I)
_SALES_VALUE = re.compile(
    r'^(?:net\s+)?sales\s*:\s*(?:US)?[$€£]\s*\d[\d,.]*'
    r'\s*(?:bn|mn|[BM]\b|million|billion)\s*,?\s*[−+-]?\d+(?:\.\d+)?%\s*'
    r'(?:Y/Y|YoY|year[- ]over[- ]year)\b', re.I)
_FORMAL_BUDGET = re.compile(
    r'\b(?:President(?:\s+[A-Z][a-z]+)?|White House|administration)\s+'
    r'(?:asked|asks|urged|urges|formally requested|formally requests|submitted|submits)\s+'
    r'Congress\b.{0,130}(?:[$€£]\s*\d[\d,.]*\s+(?:million|billion|trillion)|'
    r'\b(?:federal budget|funding request)\b)', re.I)
_BUDGET_TERMS = re.compile(r'\b(?:federal budget|funding request|military funding|discretionary spending)\b', re.I)
_REGULATOR = r'(?:DOJ|FTC|SEC|Department of Justice|Securities and Exchange Commission|Senate(?:\s+[\w-]+){0,3})'
_FORMAL_PROBE = re.compile(
    rf'\b(?:probed|investigated|subpoenaed)\s+by\s+(?:the\s+)?(?:key\s+)?{_REGULATOR}\b'
    rf'|\b{_REGULATOR}\b.{{0,35}}\b(?:opens?|opened|launches?|launched)\s+(?:an?\s+)?'
    r'(?:formal\s+)?(?:probe|investigation)\s+into\b'
    rf'|\b{_REGULATOR}\b.{{0,28}}\b(?:issued a subpoena|subpoenaed)\b', re.I)
_PROBE_HEDGE = re.compile(
    r'\b(?:not|no|denied|denies|considers?|weighs?|could|might|may|'
    r'calls? for|requested|asks? for|hypothetical|would)\b', re.I)
_SUBPOENA_REQUEST = re.compile(
    rf'\b{_REGULATOR}\b.{{0,32}}\b(?:sent|sends?|served|serves?|issues?|issued)\s+'
    r'(?:a\s+)?subpoenas?\s+to\s+(?P<target>[^,;:]{1,65}?)'
    r'\s+(?:seeking|for|over|in|regarding)\b', re.I)
_INQUIRY_SCOPE = re.compile(
    r'\b(?:Attorney General|Justice Department|DOJ)\b.{0,95}'
    r'(?:\bisn[’\x27]t|\bis not|\bwas not|\bnot)\s+(?:currently\s+)?'
    r'investigating\s+(?P<target>[^,;:]{1,65}?)\s+(?:over|for|in relation to|regarding)\b', re.I)
_NEW_COMMITMENT = re.compile(
    r'\b(?:announc(?:es?|ed|ing)|commits?|committed|approves?|approved)\s+'
    r'(?:an?\s+)?(?:US)?[$€£]\s*\d+(?:,\d{3})*(?:\.\d+)?\s+(?:million|billion)\s+'
    r'(?:investment|capital investment)\s+.{0,100}\b'
    r'(?:data cent(?:er|re)|semiconductor (?:plant|fab)|manufacturing (?:plant|facility)|'
    r'production facility|factory|new (?:plant|power station))\b', re.I)
_NEW_CAPACITY = re.compile(r'\b(?:build|construct|develop|open)\b.{0,46}\bnew\b', re.I)
_SUPPLY_COMMITMENT = re.compile(
    r'\b(?:has (?:signed |secured )?deals?|locks? in contracts?|secures?|signed|signs?|inks?)\b'
    r'.{0,90}\b(?:20[2-4]\d|(?:most|all) of (?:its|their))\b'
    r'.{0,58}\b(?:supply|capacity|output|production)\b'
    r'|\b(?:signed|signs?|inks?|secured)\s+(?:supply |purchase )?(?:deals?|contracts?)\s+'
    r'(?:running\s+)?(?:through|past|until)\s+20[2-4]\d\b', re.I)
_PRODUCT_RELEASE = re.compile(
    r'\b(?:rolls? out|rolled out|launches?|launched|makes? available)\b'
    r'.{0,95}\b(?:voice|translation|semiconductor|language|AI)\b.{0,75}'
    r'\b(?:models?|chips?|platform|service)\b', re.I)
_REPORTED_TESTIMONY = re.compile(
    r'\b(?:CEO|chief executive)\b.{0,65}\b(?P<disclosure>acknowledged|testified|stated)\b'
    r'\s+(?:under oath|in sworn testimony)\b.{0,115}'
    r'\b(?:chips?|products?|shipments?)\b.{0,38}\b(?:diverted|rerouted)\b', re.I)
_ATTRIBUTION = re.compile(r'\b(?:according to|as reported by)\b', re.I)
_DISTANT_ACTOR = re.compile(
    r'\b(?:competitor|rival|supplier to|customer of|says|said|compare[sd]?|versus|'
    r'analysts?|reportedly|report says)\b', re.I)
_LEADING_SYMBOL = re.compile(r'^\s*(?:\$\w+\s*[,/|:\-–—]?\s*)+')
_CONDITIONAL_COMMITMENT = re.compile(
    r'\b(?:if|unless|subject to approval|pending approval|in talks|rumou?red)\b', re.I)


_AMOUNT = r'(?:US)?[$€£]\s*\d+(?:,\d{3})*(?:\.\d+)?\s*(?:million|billion|mln|bln|mn|bn|[MB]\b)'
_UNESTABLISHED_ACTION = re.compile(
    r'\?|\b(?:could|might|would|may|likely|not|never|denies|denied|'
    r'consider(?:ing|s|ed)?|explor(?:es|ing|ed)|seeks?|seeking|aims?|aiming|'
    r'rumou?rs?|rumou?red|hypothetical|in talks|if|unless|pending approval|'
    r'subject to (?:approval|closing)|expected to)\b', re.I)
_FINANCING = re.compile(
    r'\b(?:secures?|secured|closes?|closed|signs?|signed|enters? into|entered into)\s+(?:an?\s+)?'
    + _AMOUNT + r'\s+(?:credit facilit(?:y|ies)|term loan|financing agreement|revolving credit line)\b'
    r'|\b(?:prices?|priced)\s+(?:an?\s+)?' + _AMOUNT
    + r'\s+(?:(?:senior|convertible|secured|unsecured)\s+){0,3}(?:notes?|bonds?)\s+offering\b'
    r'|\b(?:raises?|raised|closes?|closed)\s+(?:an?\s+)?' + _AMOUNT
    + r'\s+(?:in\s+)?(?:seed|series\s+[A-H])(?:\s+(?:round|funding|financing))?\b', re.I)
_DESIGNATION = re.compile(
    r'\b(?:is\s+|was\s+)?granted\s+(?:FDA\s+)?fast[ -]track designation\s+'
    r'(?:for|in|to treat)\s+[^.;?]{4,115}', re.I)
_ENFORCEMENT_SETTLEMENT = re.compile(
    r'\b(?:agrees? to pay|agreed to pay|to pay|will pay|ordered to pay)\s+' + _AMOUNT
    + r'\b.{0,115}\b(?:violat\w*|settle(?:s|d|ment)?|penalt(?:y|ies)|restitution|consent order)\b', re.I)
_WORKFORCE_REDUCTION = re.compile(
    r'\b(?:to lay off|lays? off|laid off|is laying off|cuts?|cut)\s+'
    r'(?:about\s+)?(?:\d{1,2}(?:\.\d+)?%\s+of\s+(?:its|the)\s+(?:staff|workforce|employees)'
    r'|\d+(?:,\d{3})*\s+(?:jobs|roles|positions|employees))\b', re.I)
_OPERATING_SCOPE = re.compile(
    r'\b(?:open(?:s|ing|ed)|expand(?:s|ing|ed)|roll(?:s|ing|ed)? out)\s+(?:its\s+)?'
    r'(?:commercial\s+)?robotaxi services?\b.{0,90}\b(?:across|in|to)\s+'
    r'(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+(?:more\s+|new\s+)?(?:cities|markets)\b'
    r'|\b(?:makes?|made|is making)\s+[A-Z][\w.-]*\b.{0,65}\bavailable\s+on[- ]premises\b'
    r'|\b(?:is|becomes?)\s+(?:the\s+)?first confirmed launch partner\s+for\s+'
    r'[\w& -]{3,65}\s+in\s+(?:the\s+)?[A-Z][\w-]*(?:\s+[A-Z][\w-]*){0,3}\b', re.I)
_CREDIT_CHANGE = re.compile(
    r"^(?:Moody[’']s(?: Ratings)?|Fitch(?: Ratings)?|S\s*&\s*P(?: Global(?: Ratings)?)?)\s+"
    r"(?P<action>upgrades?|upgraded|downgrades?|downgraded|cuts?|raises?)\s+"
    r"(?P<issuer>[^:;?!]{2,85}?)\s+(?:credit (?:rating )?\s*)?(?:to|at)\s+"
    r"['’‘\"]?(?P<rating>AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|CCC[+-]?|CC|C|SD|RD|D|"
    r"Aaa|Aa[123]|A[123]|Baa[123]|Ba[123]|B[123]|Caa[123]|Ca)['’‘\"]?(?![\w+-])"
    r"(?:\s+(?:from|on|after|following|due to)\s+[^?;]{2,130}|[,.;]?\s*)$", re.I)
_ISSUER_FORECAST = re.compile(
    r'^(?P<issuer>[\w &.()\x27’,-]{2,80}?)\s+(?:projects?|forecasts?|sees?|expects?)\s+'
    r'(?:its\s+)?(?:FY\s*)?(?:20\d{2}\s+)?(?:[^.;!?]{0,45}\s+)?'
    r'(?P<metric>sales|revenue|(?:adjusted )?EPS|earnings per share|operating margin|free cash flow)\b'
    r'[^.;!?]{0,38}(?:\d+(?:\.\d+)?\s*%|(?:US)?[$€£]\s*\d+(?:\.\d+)?)', re.I)
_ISSUER_GROWTH_FORECAST = re.compile(
    r'^(?P<issuer>[\w &.()\x27’,-]{2,80}?)\s+(?:projects?|forecasts?|sees?|expects?)\s+'
    r'(?:(?:up to|between)\s+)?\d+(?:\.\d+)?\s*%\s+'
    r'(?:sales|revenue|earnings)\s+growth\s+(?:in|for)\s+(?:FY\s*)?20\d{2}\b', re.I)
_FORECAST_PERIOD = re.compile(r'\b(?:20\d{2}|Q[1-4]|(?:next|current) fiscal (?:year|quarter))\b', re.I)
_FORECAST_NONISSUER = re.compile(
    r'\b(?:analysts?|wall street|investors?|strategists?|brokers?|research|survey|poll|consensus|could|might|may|'
    r'reaffirms?|reiterates?|previously|last year|as expected|opinion)\b|\?', re.I)
_CREDIT_OUTLOOK = re.compile(
    r'^(?:Moody[’\x27]s|Fitch(?: Ratings)?|S&P(?: Global Ratings)?)\s+'
    r'(?:affirms?|reaffirms?)\s+[^;,:?!]{3,80}\s+'
    r'(?:[A-C]{1,3}[1-3+-]?)\s+(?:credit\s+)?rating,\s+'
    r'(?:shifts?|changes?|revises?)\s+(?:the\s+)?outlook\s+to\s+'
    r'(?:negative|positive|stable)\s+(?:following|after|on|due to)\s+\S', re.I)
_SUPPLY_DISRUPTION = re.compile(
    r'\b(?:shipments?|deliveries|production)\b.{0,65}\b'
    r'(?:grinding to a halt|ground to a halt|halted|suspended|were stopped|have stopped)\b', re.I)
_DISRUPTION_CAUSE = re.compile(
    r'\b(?:because of|due to|after|from|under)\b.{0,38}\b(?:export controls?|export licences?|'
    r'export licenses?|customs checks?|factory closure|(?:closure|shutdown) of (?:a |its )?plant)\b', re.I)
_ATTRIBUTED_INQUIRY = re.compile(
    r'^(?P<target>[^:;?!]{3,100}?)\s+(?:is\s+|are\s+)?under\s+(?:formal\s+)?investigation\s+'
    r'(?:over|for|into|regarding)\s+[^?!;]{6,125}?,\s*'
    r'(?:[A-Z][a-z-]+\s+){1,3}(?:AG|Attorney General)\s+(?:says?|said)[.]?$', re.I)
_GUIDANCE_UNCHANGED = re.compile(
    r'^(?P<issuer>[^:;?!]{2,90}?)\s+(?:CEO|CFO|Chief Financial Officer|Chief Executive Officer)\s*:\s*'
    r'[^;!?]{0,105}\b(?:has|have) not changed (?:its|our|the)\s+'
    r'(?:growth |revenue |profit )?(?:forecast|outlook|guidance)\s+for\s+'
    r'(?:the\s+)?(?:next|current)\s+(?:fiscal\s+)?(?:year|quarter),\s+'
    r'with\s+demand\s+(?:still\s+)?exceeding\s+supply'
    r'(?:\s+\$[A-Z][A-Z0-9.-]{0,9})?(?:\s*\|FJ)?\.?$', re.I)


_PIVOTAL_READOUT = re.compile(
    r'\b(?:(?:meets?|met|hits?|hit)\s+(?:its |the )?(?:primary |co-primary )?(?:endpoints?|goals?)\s+'
    r'in\s+(?:(?:two|2|both|pivotal|its|a)\s+){0,3}(?:phase[ -](?:3|III)|pivotal)\b'
    r'|(?:announces?|reports?)\s+(?:positive|negative|mixed)\s+(?:top[ -]?line\s+)?'
    r'results\s+(?:from|in)\s+(?:its\s+)?phase[ -](?:3|III)\b).{2,130}\b(?:trials?|stud(?:y|ies))\b', re.I)
_FUTURE_OR_RECAP = re.compile(
    r'\b(?:plans?|intends?|expects?|expected|scheduled|set|due|prepar(?:es?|ing))\s+to\b'
    r'|\b(?:last month|last year|last quarter|recap|previously announced)\b', re.I)
_COMMERCIAL_OPERATION = re.compile(
    r'\b(?:begins?|began|enters?|entered|starts?|started|achieves?|achieved)\s+(?:full\s+)?commercial operations?\b'
    r'|\bnow\s+(?:fully\s+)?operational\s+in\s+[A-Za-z]', re.I)
_OPERATING_ASSET = re.compile(
    r'\b(?:solar|wind|nuclear|battery storage|semiconductor|manufacturing|generating|lng|production)\s+'
    r'(?:farm|facility|project|plant|terminal|site)\b', re.I)


def _source_lines(excerpt):
    return [line.strip() for line in re.split(r'[\n;•]+', excerpt) if line.strip()]


def reported_figures(title, excerpt):
    """Actual labeled values, including terse releases with a separate heading."""
    if _NOT_A_RELEASE.search(title) or '?' in title:
        return None
    lines = _source_lines(excerpt)
    if _EARNINGS_LABEL.search(title):
        metrics = {}
        for line in lines:
            if match := _BRIEF_METRIC.match(line):
                tail = line[match.end():]
                # "EPS $X expected" is a preview. A separate comparison may
                # follow a comma or an explicit "vs" after the actual amount.
                if _METRIC_PREVIEW.match(tail.strip()) or re.search(r'\b(?:projected|expected)\s*$', tail, re.I):
                    continue
                key = 'per_share' if match['metric'].lower() in {'eps', 'earnings per share'} else 'revenue'
                metrics.setdefault(key, line)
        if len(metrics) == 2:
            return EventFact('compact_earnings_release', 'actual_results', metrics['per_share'])
    if match := _MONTHLY_SALES_LABEL.search(title):
        month = match['month'].lower()[:3]
        for line in lines:
            period = re.match(rf'^(?P<month>{_MONTH})\.?\s+', line, re.I)
            if (period and period['month'].lower()[:3] == month
                    and _SALES_VALUE.search(line[period.end():])):
                return EventFact('published_monthly_sales', 'actual_results', line)
    return None


def formal_public_development(title, excerpt, *, allow_budget=False, subject=None):
    """Find an explicit procedure while keeping its status separate from its impact."""
    if allow_budget and not _NOT_A_RELEASE.search(title):
        for part in (title, *_source_lines(excerpt)):
            if (match := _FORMAL_BUDGET.search(part)) and (terms := _BUDGET_TERMS.search(part, match.start())):
                if not _PROBE_HEDGE.search(part[:terms.end()]):
                    return EventFact('formal_budget_request', 'proposal', part[:terms.end()].strip())
    if subject and '?' not in title:
        if (match := _INQUIRY_SCOPE.search(title)) and subject(match['target']):
            return EventFact('clarified_scope_of_inquiry', 'reported_formal_scope', title)
        if _PROBE_HEDGE.search(title):
            return None
        if (match := _SUBPOENA_REQUEST.search(title)) and subject(match['target']):
            return EventFact('regulatory_request_for_information', 'reported_formal_action', title)
        if (match := _FORMAL_PROBE.search(title)) and subject(title):
            # In the passive form, the target must be in the probed clause.
            # Names or symbols in a later comparison are not sufficient.
            lead = title[:match.start()].strip()
            target = title[match.end():].split(';', 1)[0].strip()
            if subject(lead if re.match(r'(?:probed|investigated|subpoenaed)', match[0], re.I) else target):
                return EventFact('reported_formal_inquiry', 'reported_formal_action', title)
    return None


def watchlist_business_development(title, excerpt, subject):
    """Require the watched issuer to own the action, or to be its explicit target."""
    leads = re.split(r'\s+[–—]\s+|;\s*|(?<=[.!])\s+|,\s+(?=(?:says?|said)\b)', title, flags=re.I)
    for part in leads:
        claim = _LEADING_SYMBOL.sub('', part).strip()
        if (not claim or '?' in claim or _PROBE_HEDGE.search(claim)
                or _NOT_A_RELEASE.search(claim) or _CONDITIONAL_COMMITMENT.search(claim)):
            continue
        for rule, kind, status in (
            (_NEW_COMMITMENT, 'announced_material_investment', 'announced_commitment'),
            (_SUPPLY_COMMITMENT, 'reported_supply_commitment', 'reported_business_action'),
            (_PRODUCT_RELEASE, 'named_product_release', 'reported_product_availability'),
        ):
            if (match := rule.search(claim)) and subject(claim[:match.start()]) and not _DISTANT_ACTOR.search(claim[:match.start()]):
                if rule == _NEW_COMMITMENT and not _NEW_CAPACITY.search(match[0]):
                    kind = 'announced_facility_investment'
                return EventFact(kind, status, claim[:match.end()].strip())
    for part in _source_lines(excerpt):
        if ((match := _REPORTED_TESTIMONY.search(part)) and _ATTRIBUTION.search(part)
                and subject(part[:match.start('disclosure')]) and not _PROBE_HEDGE.search(part)):
            return EventFact('attributed_sworn_testimony', 'attributed_testimony', part)
    return None


def reported_company_development(title, subject=None):
    """Find a concrete reported company action with its stated status."""
    claim = _LEADING_SYMBOL.sub('', title).strip()
    if not claim or _UNESTABLISHED_ACTION.search(claim) or _NOT_A_RELEASE.search(claim):
        return None
    if subject is None and _CREDIT_OUTLOOK.search(claim):
        return EventFact('attributed_credit_outlook_change', 'reported_outlook_change', claim)
    if match := _COMMERCIAL_OPERATION.search(claim):
        actor = claim[:match.start()].strip()
        if (_OPERATING_ASSET.search(claim) and actor and not _DISTANT_ACTOR.search(actor)
                and not _FUTURE_OR_RECAP.search(claim) and (subject is None or subject(actor))):
            return EventFact('completed_commercial_operation', 'reported_operation', claim)
    for pattern, kind, status in (
        (_FINANCING, 'quantified_company_financing', 'reported_financing'),
        (_DESIGNATION, 'clinical_fast_track_designation', 'reported_designation'),
        (_PIVOTAL_READOUT, 'reported_pivotal_trial_results', 'reported_trial_results'),
        (_ENFORCEMENT_SETTLEMENT, 'quantified_enforcement_payment', 'reported_payment'),
        (_WORKFORCE_REDUCTION, 'quantified_workforce_reduction', 'reported_reduction'),
        (_OPERATING_SCOPE, 'concrete_operating_expansion', 'reported_expansion'),
    ):
        if not (match := pattern.search(claim)):
            continue
        if pattern is _PIVOTAL_READOUT and _FUTURE_OR_RECAP.search(claim):
            continue
        actor = claim[:match.start()].strip()
        if actor and not _DISTANT_ACTOR.search(actor) and (subject is None or subject(actor)):
            return EventFact(kind, status, claim)
    return None


def rated_issuer_change(passage, subject=None):
    claim = re.sub(r'\s*\|FJ$', '', passage).strip()
    match = _CREDIT_CHANGE.fullmatch(claim)
    if not match or _UNESTABLISHED_ACTION.search(claim) or _FUTURE_OR_RECAP.search(claim):
        return None
    issuer = match['issuer']
    if (re.search(r'\b(?:price target|equity rating|stock recommendation)\b', issuer, re.I)
            or (subject is not None and not subject(issuer))):
        return None
    return EventFact('issuer_credit_rating_change', 'reported_credit_rating_action', claim)


def quantified_issuer_forecast(passage, subject=None):
    claim = re.sub(r'\s*\|FJ$', '', passage).strip()
    match = _ISSUER_FORECAST.match(claim) or _ISSUER_GROWTH_FORECAST.match(claim)
    if (not match or not _FORECAST_PERIOD.search(claim) or _FORECAST_NONISSUER.search(claim)
            or _DISTANT_ACTOR.search(match['issuer'])
            or (subject is not None and not subject(match['issuer']))):
        return None
    return EventFact('quantified_issuer_forecast', 'reported_guidance', claim)


def reported_supply_disruption(excerpt, subject):
    """Require the watched issuer's explicit interruption and its operational cause."""
    for part in _source_lines(excerpt):
        if (match := _SUPPLY_DISRUPTION.search(part)) and not (
                _UNESTABLISHED_ACTION.search(part) or _DISTANT_ACTOR.search(part[:match.start()])
                or re.search(r'\b(?:will|planned?|set to)\b', match[0], re.I)):
            if _DISRUPTION_CAUSE.search(part) and subject(part[:match.start()]):
                return EventFact('reported_supply_disruption', 'reported_disruption', part)
    return None


def attributed_company_disclosure(title, subject=None):
    """Keep an attributed inquiry or issuer disclosure at its reported status."""
    if (match := _ATTRIBUTED_INQUIRY.fullmatch(title)) and not (
            _PROBE_HEDGE.search(match['target']) or _UNESTABLISHED_ACTION.search(match['target'])):
        if subject is None or subject(match['target']):
            return EventFact('attributed_active_inquiry', 'reported_inquiry', title)
    if (match := _GUIDANCE_UNCHANGED.fullmatch(title)) and not _DISTANT_ACTOR.search(match['issuer']):
        if subject is None or subject(match['issuer']):
            return EventFact('issuer_guidance_unchanged_with_capacity_context', 'reported_guidance_unchanged', title)
    return None
