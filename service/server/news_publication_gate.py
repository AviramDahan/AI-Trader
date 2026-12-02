"""Evaluate a public news item against one source-based editorial policy."""
import re
from typing import NamedTuple

from news_analyst_routing import BROAD_TYPES, is_analyst_update
from news_official_macro import bulletin
from news_public_facts import finding_evidence, hold_reason, source_reason
from news_public_importance import source_importance
from news_public_noise import public_noise_reason
from news_quality import source_facts
from news_report_routing import has_financial_values, has_reported_results
from news_topic_materiality import market_has_material_fact, tariff_proposal

VERSION = 'source-publication-v2'
PUBLIC_TOPICS = BROAD_TYPES | {'watchlist_news'}
YAHOO_PROVIDERS = {'yahoo_priority', 'scanner_yahoo'}

_UNCERTAINTY = re.compile(
    r'\b(?:rumou?rs?|unconfirmed|could|might|may|reportedly|allegedly|in talks|'
    r'considers?|weighs?|not expected|has not|did not|expects? to)\b', re.I)
_RECAP = re.compile(
    r"^(?:[\w &.'-]+ )?(?:shares?|stock|futures)\s+(?:rall\w*|gain\w*|jump\w*|"
    r'ris\w*|rose|up|down|fell|fall\w*|climb\w*|sink\w*|drop\w*|slid\w*)\b'
    r"|\b(?:midday recap|market recap|market wrap|market movers|top gainers|"
    r'what to watch|headlines to watch|today.s (?:gainers|losers))\b', re.I)
_RECAP_CONTEXT = re.compile(
    r'\b(?:as|after|following|because|amid|on news|despite|approval|'
    r'decision|contracts?|guidance|results|investigation|statement|held talks|'
    r'in talks|reports? says?|reported|reportedly)\b', re.I)
_PRICE_TABLE = re.compile(
    r'^\s*(?:currency strength chart|top premarket gainers and losers|'
    r'equity index futures scoreboard)\s*:', re.I)
_FACT_CLAUSE = re.compile(
    r'\b(?:raised|increased|cut|lowered|reduced|grew|fell|rose|declined|'
    r'completed|closed|opened|authorized|approved|rejected|recalled|'
    r'expanded|resumed|suspended|signed|canceled|cancelled|launched|'
    r'confirmed|adopted|issued|introduced|identified)\b', re.I)
_DETAIL = re.compile(
    r'\b(?:to|from|by)\s+(?:[$€£]\s*)?\d|\b\d[\d,.]*\s*(?:%|basis points?|'
    r'bps\b|million\b|billion\b|units\b|jobs\b|facilities\b|MW\b|GW\b)'
    r'|\b(?:effective|starting) (?:on )?(?:20\d{2}|[A-Z][a-z]+ \d)|'
    r'\b(?:primary endpoint|operations at|production at|supply of)\b', re.I)
_PAST_REPORT_NOTICE = re.compile(
    r'^[^.!?]{2,110}\b(?:published|released|issued)\s+[^.!?]{0,100}\breport(?: on [^.!?]+)?[.!]?$', re.I)
_TARIFF_PROPOSAL_WITH_RATE = re.compile(
    r'\b(?:USTR|U\.?S\.? Trade Representative|Trump administration)\b.{0,55}'
    r'\b(?:proposes?|proposed)\b.{0,100}\b\d{1,3}(?:\.\d+)?%\s+(?:import\s+)?tariffs?\b', re.I)
_SECTOR_ACTION = re.compile(
    r'\b(?:OPEC\+?|IEA|United States|U\.?S\.?|White House|European Union|'
    r'Congress|Senate|Supreme Court|Treasury|government)\b.{0,100}'
    r'\b(?:approves?|rejects?|passes|passed|signs?|signed|authorizes?|imposes?|'
    r'removes?|suspends?|suspended|cuts?|extends?|restores?)\b.{0,95}'
    r'\b(?:funding bill|economic stimulus|debt ceiling|production (?:cuts?|quota)|'
    r'oil output|strategic petroleum reserve|government shutdown|export licen[cs]es?)\b', re.I)


_RESULTS_SCHEDULE = re.compile(
    r'\b(?:to|will) (?:announce|release|report|publish)\b.{0,110}'
    r'\b(?:earnings|(?:financial )?results)\b.{0,80}\b(?:on|after|before|in)\b', re.I)
_MACRO_PREVIEW = re.compile(r'\b(?:preview|nowcast|what to expect)\b', re.I)
_HEALTH_AUTHORITY = r'(?:FDA|EMA|MHRA|Health Canada|European Commission|European Medicines Agency)'
_REGULATORY_OUTCOME = re.compile(
    rf'\b{_HEALTH_AUTHORITY}\b.{{0,85}}\b(?:approves?|approved|rejects?|rejected|clears?|cleared)\b'
    rf'|\b(?:gets?|receives?|received|wins?|won|secures?|secured)\b.{{0,45}}'
    rf'\b{_HEALTH_AUTHORITY}\s+(?:approval|clearance)\b', re.I)
_AUTHORITY_FINDING = re.compile(
    r'^.{0,85}\b(?:regulator|commission|authority|central bank|federal agency)\s*:\s*'
    r'.{0,30}\b(?:found evidence|found no evidence|reported|concluded)\b'
    r'.{8,150}\b(?:margins?|pricing|rates?|lending|concentration|trade|supply)\b', re.I)
_MACRO_FACT = re.compile(
    r'\b(?:construction spending|job openings|ISM (?:manufacturing |services )?PMI|'
    r'(?:manufacturing|services|composite) PMI|consumer spending|budget balance|'
    r'trade balance|factory orders|durable goods orders)\b'
    r'.{0,65}?(?:\b(?:actual|came in at|stood at|was at|remained at|rose|fell|grew|increased|'
    r'decreased|jumped|surged|dropped|declined|at)\s+|:\s*)'
    r'(?:by\s+|to\s+)?[-+]?\d', re.I)
_RELEASE_PERIOD = re.compile(
    r'\b(?:Q[1-4]|[1-4]Q|quarter|prev(?:ious)?|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*|'
    r'(?:year|month)[- ]over[- ](?:year|month))\b', re.I)
_RESULT_CATALYST = re.compile(
    r'\b(?:earnings|EPS|revenue|profit)\b.{0,40}\b(?:miss(?:es|ed)?|beat(?:s)?|'
    r'rose|grew|fell|declined|increased|decreased|growth)\b', re.I)


class Decision(NamedTuple):
    disposition: str
    topic: str
    reason: str
    evidence: str = ''


def _clauses(title, excerpt):
    if title:
        yield title
    for clause in re.split(r'(?<!\b[A-Z])[.!?]\s+|[\n;]+', excerpt):
        clause = ' '.join(clause.split())
        if clause and clause != title:
            yield clause


def decide(row, topic, *, watched=()):
    """A review outcome preserves uncertainty when the source doesn't establish a decision."""
    if topic not in PUBLIC_TOPICS:
        return Decision('specialist', topic, 'existing_specialist_route')
    facts = source_facts(row)
    title, excerpt = facts['title'], facts['source_excerpt']
    provider = row.get('provider')
    if not title:
        return Decision('hold', topic, 'source_missing')
    if _RESULTS_SCHEDULE.search(title) and not (has_reported_results(title, excerpt)
                                                and has_financial_values(title, excerpt)):
        return Decision('hold', topic, 'scheduled_results_without_actuals')
    if topic == 'market_news' and _MACRO_PREVIEW.search(title):
        return Decision('hold', topic, 'scheduled_release_without_actuals')
    if reason := public_noise_reason(row):
        return Decision('hold', topic, reason)
    if topic in BROAD_TYPES and is_analyst_update(title, excerpt):
        return Decision('specialist', 'analyst_update', 'verified_analyst_action', title)
    if has_reported_results(title, excerpt) and has_financial_values(title, excerpt):
        return Decision('specialist', 'company_report', 'reported_period_and_figures',
                        next((part for part in _clauses(title, excerpt) if has_financial_values(part)), title))
    if reason := source_reason(row):
        return Decision('hold', topic, hold_reason(row, reason))
    if not excerpt and _PAST_REPORT_NOTICE.fullmatch(title):
        return Decision('hold', topic, 'report_source_empty')

    def decision(disposition, reason, evidence):
        if disposition == 'direct' and provider in YAHOO_PROVIDERS:
            return Decision('digest', topic, reason, evidence)
        return Decision(disposition, topic, reason, evidence)

    clauses = tuple(_clauses(title, excerpt))
    recap = bool(_RECAP.search(title))
    matched = ()
    watch_reason = None
    if topic == 'watchlist_news':
        from news_pipeline import _notification_subject
        from news_watchlist_editorial import decision as watchlist_decision

        # The claimed topic/ticker is not proof that the company is the subject.
        matched = [(ticker, name) for ticker, name in watched
                   if _notification_subject(row, ticker, name, watchlist=True, allow_question=True)]
        if not matched:
            return Decision('hold', topic, 'watchlist_subject_not_verified')
        outcomes = [watchlist_decision(row, ticker, name)[0] for ticker, name in matched]
        if None in outcomes:
            if not _UNCERTAINTY.search(title):
                return decision('direct', 'watchlist_material_event', title)
            return Decision('review', topic, 'unconfirmed_development')
        watch_reason = outcomes[0]
        if not all(reason in {'watchlist_material_fact_missing', 'watchlist_price_only'} for reason in outcomes):
            return Decision('hold', topic, watch_reason)
    elif topic == 'market_news':
        if tariff_proposal(title) or _TARIFF_PROPOSAL_WITH_RATE.search(title):
            return decision('direct', 'formal_policy_proposal', title)
        if bulletin(row, excerpt):
            evidence = next((finding['excerpt'] for finding in finding_evidence(title, excerpt)), excerpt)
            return decision('direct', 'official_release_with_values', evidence)
        if market_has_material_fact(title, excerpt):
            evidence = next((part for part in clauses if market_has_material_fact(part, '')), title)
            return decision('direct', 'market_development', evidence)
        if _SECTOR_ACTION.search(title) and not _UNCERTAINTY.search(title):
            return decision('direct', 'sector_policy_action', title)
        for part in clauses:
            if _MACRO_FACT.search(part) and _RELEASE_PERIOD.search(part) and not _UNCERTAINTY.search(part):
                return decision('direct', 'measured_macro_release', part)
        if _AUTHORITY_FINDING.search(title):
            return decision('digest', 'attributed_regulatory_finding', title)

    important, reason = source_importance(title, excerpt)
    if not important and reason in {'public_quality_opinion_or_promotion', 'public_quality_preview_or_recap'}:
        return Decision('hold', topic, reason)
    # A quote or index move needs its own documented reason; a large percent
    # or a mention in the model's interpretation cannot supply one.
    if _PRICE_TABLE.search(title) and not _RECAP_CONTEXT.search(title):
        return Decision('hold', topic, 'price_or_market_recap')
    if recap:
        catalysts = tuple(re.split(r'\b(?:as|after|following|despite)\b', title, flags=re.I))[1:]
        for part in (*catalysts, *clauses[1:]):
            actual = has_financial_values(part) or (
                _RELEASE_PERIOD.search(part) and _DETAIL.search(part)
                and not re.search(r'\b(?:forecast\w*|project\w*|next|guidance)\b', part, re.I))
            if _RESULT_CATALYST.search(part) and actual and not _UNCERTAINTY.search(part):
                return decision('digest', 'price_led_story_with_actual_result', part.strip())
        if not _RECAP_CONTEXT.search(title) and not any(
                _FACT_CLAUSE.search(part) and _DETAIL.search(part) for part in clauses[1:]):
            return Decision('hold', topic, 'price_or_market_recap')
        return Decision('review', topic, watch_reason or 'catalyst_not_established')
    for part in clauses:
        if _REGULATORY_OUTCOME.search(part) and not _UNCERTAINTY.search(part):
            if topic != 'watchlist_news' or any(
                    _notification_subject({**row, 'title': part}, ticker, name, watchlist=True)
                    for ticker, name in matched):
                return decision('direct', 'named_regulatory_outcome', part)
    if topic != 'watchlist_news' and important and not _UNCERTAINTY.search(title):
        return decision('direct', 'material_company_event', title)
    findings = finding_evidence(title, excerpt)
    if findings and topic != 'watchlist_news':
        return decision('digest', 'report_with_source_finding', findings[0]['excerpt'])
    if topic != 'watchlist_news' and not _UNCERTAINTY.search(title):
        for part in clauses:
            if _FACT_CLAUSE.search(part) and _DETAIL.search(part) and not _UNCERTAINTY.search(part):
                return decision('digest', 'reported_development_with_detail', part)
    return Decision('review', topic, watch_reason or ('unconfirmed_development' if _UNCERTAINTY.search(title)
                                                   else 'material_change_not_established'))
