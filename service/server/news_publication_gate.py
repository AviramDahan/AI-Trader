"""Evaluate a public news item against one source-based editorial policy."""
import os
import re
from datetime import date
from typing import NamedTuple

from news_analyst_routing import BROAD_TYPES, is_analyst_update
from news_copy import has_source_detail
from news_confirmed_market_event import confirmed_market_event
from news_event_evidence import (
    attributed_company_disclosure, formal_public_development, reported_company_development,
    reported_figures, reported_supply_disruption, watchlist_business_development,
    quantified_issuer_forecast, rated_issuer_change,
)
from news_events.macro_rules import reported_market_movement, reported_weekly_comparison
from news_official_macro import bulletin
from news_public_facts import finding_evidence, hold_reason, source_reason
from news_public_importance import source_importance
from news_public_noise import public_noise_reason
from news_publication_review import evidence as review_evidence
from news_quality import source_facts
from news_report_routing import has_financial_values, has_reported_results
from news_topic_materiality import market_has_material_fact, tariff_proposal

VERSION = 'source-publication-v18'
COMPATIBLE_DIGEST_VERSIONS = frozenset({
    'source-publication-v11', 'source-publication-v12', 'source-publication-v13', 'source-publication-v14',
    'source-publication-v15', 'source-publication-v16', 'source-publication-v17', VERSION,
})
FLAG = 'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED'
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
_EARNINGS_PREVIEW = re.compile(
    r'\b(?:gear up for|what to expect from|preview)\b.{0,95}\b(?:earnings|results)\b', re.I)
_EARNINGS_RETROSPECTIVE = re.compile(
    r'\b(?:revisiting|looking back at)\b.{0,100}\b(?:earnings|results)\b'
    r'|\b(?:earnings|financial results)\b.{0,50}\b(?:drive|drove|drove its)\b'
    r'.{0,65}\b(?:outperformance|underperformance)\b', re.I)
_DATED_RECAP = re.compile(r'^.{0,80}\b(?:recaps?|revisits?|looks back at)\b.{0,100}'
                          r'\b(?:announced|released|reported) on (20\d{2}-\d{2}-\d{2})[.!]?$', re.I)
_URGENT_ISSUER_ACTION = re.compile(
    r'^[^:;!?]{2,80}?\s+(?:files? for (?:chapter 11|bankruptcy)|'
    r'(?:suspends?|suspended) (?:its )?(?:dividend|operations)|'
    r'(?:initiates?|announces?) (?:an? )?(?:voluntary |mandatory )?(?:product )?recall of)\b', re.I)
_CONDITIONAL_ACTION = re.compile(
    r'\?|\b(?:may|might|could|plans?|proposes?|intends?|preparing|potential|subject to)\b', re.I)


def verified_urgent_wire(row, title, excerpt):
    from urllib.parse import urlsplit

    from news_events.yahoo_press_release import HOST, SOURCE_KIND, WIRES
    from news_source_links import safe_source_url

    publisher = str(row.get('original_publisher') or row.get('publisher') or '').strip().casefold()
    return (row.get('provider') == 'yahoo_priority' and row.get('source_kind') == SOURCE_KIND
            and publisher in WIRES and urlsplit(safe_source_url(row.get('url') or '')).hostname == HOST
            and bool(_URGENT_ISSUER_ACTION.search(title))
            and not _CONDITIONAL_ACTION.search(title)
            and not _CONDITIONAL_ACTION.search(excerpt[:180]))
_FILING_DELAY = re.compile(
    r'^.{2,100}?\s+(?P<status>expects? (?:an? )?delay (?:to|in)|'
    r'(?:announces?|confirms?) (?:an? )?delay (?:to|in)|(?:delays?|delayed|postpones?|postponed))'
    r'\s+.{0,110}\b(?:submission|filing|application)\b', re.I)
_REGULATED_FILING = re.compile(
    rf'\b(?:{_HEALTH_AUTHORITY}|regulatory|marketing authori[sz]ation|'
    r'drug (?:approval|application|filing|submission)|NDA|BLA|clinical|treatment)\b', re.I)
_DOUBTFUL_DELAY = re.compile(
    r'\?|\b(?:may|might|could|would|whether|if|rumou?rs?|unconfirmed|'
    r'not|denies?|denied|reportedly|according to sources|analysts?|investors?)\b', re.I)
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
_RESULT_REPORTED_AMOUNT = re.compile(
    r'\b(?:recorded|posted|reports?|reported|books?|booked)\s+(?:a\s+)?'
    r'(?:(?:US)?[$€£]\s*\d[\d,.]*\s*(?:bn|mn|million|billion)?'
    r'|\d[\d,.]*\s+(?:million|billion|trillion)\s+[A-Za-z ]{2,18}\s*\([$€£][^)]{1,25}\))'
    r'\s+(?:net\s+)?(?:profit|loss)\b', re.I)
_RESULT_PERIOD = re.compile(
    r'\b(?:Q[1-4]|[1-4]Q|(?:first|second|third|fourth)[- ]quarter|'
    r'(?:FY|fiscal year)\s*20\d{2})\b', re.I)
_RESULT_HEDGE = re.compile(r'\b(?:expected|forecast|estimated|could|might|projected|prior|previous)\b', re.I)
_OPERATIONAL_PROJECT = re.compile(
    r'\b(?:told|informed|notified)\s+(?:its\s+)?(?:suppliers?|customers?|contractors?)\b'
    r'.{0,105}\b(?:project|production|shipment|deliveries)\b.{0,50}'
    r'\b(?:on hold|suspended|halted|cancelled|canceled|paused)\b', re.I)
_TRADE_CONSULTATION = re.compile(
    r'\b(?:USTR|U\.?S\.? Trade Representative)\s*:.{0,75}\b(?:section 301|tariffs?)\b'
    r'.{0,55}\bcomments\b.{0,55}\b(?:by|until)\s+[A-Z][a-z]+\s+\d{1,2}\b', re.I)
_ROUTINE_REMARK = re.compile(
    r'\bwe(?:[’\x27]ll| will) let (?:the )?(?:investigations?|reviews?) play out\b'
    r'|\b(?:recaps?|reiterates?)\b.{0,45}\b(?:previous|prior|product) announcement\b'
    r'|\b(?:replaces?|replaced)\b.{0,30}\bhomepage with a tribute\b'
    r'|\b(?:be|are|were) (?:very |deeply )?concerned about the threat of\b', re.I)
_ROUTINE_PRICE = re.compile(
    r'\b(?:at|near|new)\s+(?:an?\s+)?(?:record|all[- ]time)|'
    r'\b(?:largest|biggest|worst|best) (?:day|week|month|fall|gain)|'
    r'\b(?:all[- ]time|record|multi[- ]year|\d+[- ]year)\s+(?:high|low)\b', re.I)
_QUESTION_TAIL = re.compile(r'(?<=[.!])\s+(?=(?:but\s+)?(?:why|what|how|should|could)\b[^?]{1,130}\?\s*$)', re.I)
_SUBSTANTIVE_QUOTE = re.compile(
    r'\b(?:warned|admitted|acknowledged|disclosed|confirmed)\b|\bdividend (?:cushion|coverage)\b', re.I)
_JOINT_ROLLOUT = re.compile(
    r'\bpartnership (?:deepens?|expands?) with\b.{0,65}\b(?:platform|service|facility|network)\b'
    r'|\b(?:launches?|rolls out|unveils?)\b.{0,80}\b(?:model|platform|service|network|'
    r'translate|infrastructure|clinical trial|product)\b.{0,65}\b(?:with|for|across|to users)\b', re.I)
_REGULATORY_SUBPOENA = re.compile(
    r'\b(?:DOJ|FTC|SEC|Department of Justice)\b.{0,45}'
    r'\b(?:subpoenas?|issued (?:a |an )?subpoena|opens (?:a |an )?formal (?:probe|investigation))\b', re.I)
_FUND_STAKE_CHANGE = re.compile(
    r'^(?:[^:;]{0,100}\b)?(?:fund|hedge fund|asset manager|investment firm|billionaire)\b'
    r'.{0,115}\b(?:grew|raised|cut|trimmed|added to|reduced|increased)\b.{0,75}'
    r'\b(?:stake|holding|holdings)\b.{0,70}\bshares\b', re.I)
_GOVERNANCE_OR_DEAL = re.compile(
    r'\b(?:activist|control|board seats?|voting agreement|tender offer|'
    r'takeover|merger|acquisition|buyback|repurchase)\b', re.I)
_LOCAL_CRIMINAL_NOTICE = re.compile(
    r'\b(?:sentenced|pleads? guilty|pleaded guilty|convicted)\b.{0,80}'
    r'\b(?:alien smuggling|drug trafficking|trafficking (?:meth|fentanyl)|firearms?|machineguns?)\b', re.I)
_MARKET_CONNECTION = re.compile(
    r'\b(?:issuer|market manipulation|bank|securit(?:y|ies) fraud|company|corporation|'
    r'supply chain|trade route|sanctions?|insider|export controls?)\b', re.I)
_SECURITY_OCCURRENCE = re.compile(
    r'\b(?:suffers?|suffered|hit by|has been hit by|confirms?|confirmed|reports?|reported)\s+'
    r'(?:(?:an?|the|major)\s+){0,2}(?:cyber[ -]?attack|data breach|security breach)\b', re.I)
_SECURITY_INQUIRY = re.compile(
    r'\b(?:is|are|was|were)\s+(?:still\s+)?investigating\s+'
    r'(?:(?:an?|the|possible|suspected|potential|reported)\s+){0,3}'
    r'(?:cyber[ -]?attack|(?:cybersecurity|security|data) breach|security incident)\b', re.I)
_PRECAUTION = re.compile(r'\b(?:as a precaution|out of (?:an )?abundance of caution)\b', re.I)
_UNCHANGED_DISTRICT_SURVEY = re.compile(
    r"^(?:Fed(?:eral Reserve)? )?Beige Book:\s+(?:prices|wages|employment)\s+"
    r"(?:increased|grew|rose|declined|fell)\s+(?:modestly|moderately|slightly)\s+overall,\s+"
    r"as in the (?:prior|previous) reporting period\.?(?:\s*\|FJ)?$", re.I)
_CONTRACT_SETTLEMENT = re.compile(
    r'^.{0,90}\bfutures?\s+settle(?:s|d)?\s+at\s+\$?\d[\d,.]*'
    r'(?:/[A-Za-z]+)?(?:\s+(?:\$\w+)?)?(?:\|FJ)?[.!]?$', re.I)
_MONTHLY_SALES_TOTAL = re.compile(
    r'\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+'
    r'(?:total\s+)?(?:vehicle |EV )?sales\s+\d[\d,.]*\s*[,;]\s*'
    r'[-+−]?\d+(?:\.\d+)?%\s*(?:YoY|year[- ]over[- ]year)\b', re.I)


class Decision(NamedTuple):
    disposition: str
    topic: str
    reason: str
    evidence: str = ''
    event_status: str = ''


def enabled():
    from news_quality import unvetoed_public_flow

    return os.getenv(FLAG, 'false').strip().lower() == 'true' and unvetoed_public_flow()


def covers_general_stock(row):
    from news_direction_routing import enabled as directional
    from telegram_topics import thread_id_for_event

    market = thread_id_for_event('market_news')
    return bool(market and market == thread_id_for_event('stock_news')
                and not (directional() and row.get('quality_version') in (2, 3)))


def publication_decision(conn, row, kind, tickers):
    """Evaluate the existing general/watchlist destination in Phase 1."""
    if kind not in {'market_news', 'stock_news', 'watchlist_news'} or not enabled():
        return None
    if kind == 'stock_news' and not covers_general_stock(row):
        return None
    from news_events.control import state

    if state(conn)['mode'] != 'phase1':
        return None
    watched = ()
    if kind == 'watchlist_news' and tickers:
        slots = ','.join('?' for _ in tickers)
        watched = tuple((item['ticker'], item['company']) for item in conn.execute(
            f'SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1 AND ticker IN ({slots})',
            tuple(tickers)))
    return decide(row, kind, watched=watched)


def _clauses(title, excerpt):
    if title:
        yield title
    for clause in re.split(r'(?<!\b[A-Z])[.!?]\s+|[\n;]+', excerpt):
        clause = ' '.join(clause.split())
        if clause and clause != title:
            yield clause


def _reported_result_evidence(title, excerpt):
    if has_reported_results(title, excerpt) and has_financial_values(title, excerpt):
        return next((part for part in _clauses(title, excerpt) if has_financial_values(part)), title)
    if _RESULT_REPORTED_AMOUNT.search(title) and not _RESULT_HEDGE.search(title):
        return next((part for part in _clauses(title, excerpt) if _RESULT_PERIOD.search(part)
                     and _RESULT_REPORTED_AMOUNT.search(part) and not _RESULT_HEDGE.search(part)), '')
    return ''


def _watchlist_fact(title, subject):
    # Only a separately stated fact may precede an editorial question.
    lead = _QUESTION_TAIL.split(title, maxsplit=1)[0].strip()
    price_tail = re.split(r'\b(?:as|after|following)\b', lead.split(';', 1)[0], maxsplit=1, flags=re.I)
    if (len(price_tail) == 2 and subject(price_tail[0]) and _REGULATORY_SUBPOENA.search(price_tail[1])
            and re.search(r'\bsubpoenas?\s+(?:it|the company)\b', price_tail[1], re.I)
            and not _UNCERTAINTY.search(lead)):
        return 'direct', 'reported_regulatory_subpoena', price_tail[1].strip()
    if subject(lead) and not _UNCERTAINTY.search(lead) and _JOINT_ROLLOUT.search(lead):
        return 'digest', 'named_operating_development', lead
    if not _UNCERTAINTY.search(title) and _OPERATIONAL_PROJECT.search(title):
        return 'digest', 'reported_project_interruption', title
    return None


def regulatory_filing_delay_status(passage):
    match = _FILING_DELAY.match(passage)
    if not match or not _REGULATED_FILING.search(passage) or _DOUBTFUL_DELAY.search(passage):
        return ''
    return 'expected_delay' if match['status'].lower().startswith('expect') else 'reported_delay'


def dated_retrospective(title, published_at):
    match = _DATED_RECAP.fullmatch(title)
    if not match:
        return False
    try:
        return date.fromisoformat(match[1]) < date.fromisoformat(str(published_at)[:10])
    except ValueError:
        return False


def decide(row, topic, *, watched=()):
    """A review outcome preserves uncertainty when the source doesn't establish a decision."""
    if topic not in PUBLIC_TOPICS:
        return Decision('specialist', topic, 'existing_specialist_route')
    facts = source_facts(row)
    title, excerpt = facts['title'], facts['source_excerpt']
    provider = row.get('provider')
    if not title:
        return Decision('hold', topic, 'source_missing')
    if provider == 'global_voices':
        if topic == 'market_news' and market_has_material_fact(title, excerpt):
            return Decision('direct', topic, 'licensed_material_market_news', title)
        return Decision('hold', topic, 'licensed_no_market_fact')
    if not excerpt and dated_retrospective(title, row.get('published_at')):
        return Decision('hold', topic, 'retrospective_without_current_result', title, 'historical_event')
    figures = reported_figures(title, excerpt)
    result_evidence = _reported_result_evidence(title, excerpt)
    if figures and figures.kind == 'compact_earnings_release':
        result_evidence = figures.passage
    if (_RESULTS_SCHEDULE.search(title) or _EARNINGS_PREVIEW.search(title)) and not result_evidence:
        return Decision('hold', topic, 'scheduled_results_without_actuals')
    if not result_evidence and _EARNINGS_RETROSPECTIVE.search(title):
        return Decision('hold', topic, 'retrospective_without_current_result')
    if topic == 'market_news' and _MACRO_PREVIEW.search(title):
        return Decision('hold', topic, 'scheduled_release_without_actuals')
    if reason := public_noise_reason(row):
        return Decision('hold', topic, reason)
    from news_event_selection import (editorial_hold, acquisition, buyback_issuer, authorized_buyback,
                                      unanchored_recap, unanchored_performance)
    if provider in YAHOO_PROVIDERS and (
            (not excerpt and unanchored_recap(title))
            or (unanchored_performance(title) and not has_source_detail(title, excerpt))):
        return Decision('hold', topic, 'retrospective_without_current_result', title, 'historical_event')
    if topic in BROAD_TYPES and (reason := editorial_hold(title)):
        return Decision('hold', topic, reason)
    if not rated_issuer_change(title) and is_analyst_update(title, excerpt):
        return Decision('specialist', 'analyst_update', 'verified_analyst_action', title)
    if result_evidence:
        return Decision('specialist', 'company_report', 'reported_period_and_figures',
                        result_evidence, 'actual_results')
    if reason := source_reason(row):
        return Decision('hold', topic, hold_reason(row, reason))
    if _SECURITY_OCCURRENCE.search(title) and _SECURITY_INQUIRY.search(excerpt) and _PRECAUTION.search(excerpt):
        return Decision('review', topic, 'security_incident_scope_or_confirmation_unclear')
    if not excerpt and _PAST_REPORT_NOTICE.fullmatch(title):
        return Decision('hold', topic, 'report_source_empty')

    def decision(disposition, reason, evidence, event_status=''):
        if disposition == 'direct' and provider in YAHOO_PROVIDERS:
            disposition = 'digest'
        return Decision(disposition, topic, reason, evidence, event_status)

    from news_source_signals import incident
    if topic in BROAD_TYPES and (event := incident(title, excerpt)):
        return decision('direct', event, title, 'reported_disruption')

    if topic in BROAD_TYPES and not excerpt and not _UNCERTAINTY.search(title):
        if acquisition(title):
            return decision('digest', 'named_acquisition', title)
        if provider in YAHOO_PROVIDERS and authorized_buyback(title):
            return decision('digest', 'share_buyback_authorized', title)
        if provider in YAHOO_PROVIDERS and buyback_issuer(title):
            return decision('digest', 'share_buyback_completed', title)
    clauses = tuple(_clauses(title, excerpt))
    recap = bool(_RECAP.search(title))
    has_detail = has_source_detail(title, excerpt)
    if not has_detail and _UNCHANGED_DISTRICT_SURVEY.fullmatch(title):
        return Decision('hold', topic, 'routine_survey_repeats_prior_period')
    if not has_detail and _ROUTINE_REMARK.search(title):
        return Decision('hold', topic, 'routine_remark_without_new_fact')
    if (_FUND_STAKE_CHANGE.search(title) and not _GOVERNANCE_OR_DEAL.search(title + ' ' + excerpt)):
        return Decision('hold', topic, 'routine_fund_holding')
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
        def subject(text):
            return any(_notification_subject({**row, 'title': text}, ticker, name,
                       watchlist=True, allow_question=True) for ticker, name in matched)

        for part in clauses:
            for recognize in (rated_issuer_change, quantified_issuer_forecast):
                if development := recognize(part, subject):
                    return decision('digest', development.kind, development.passage, development.status)
        if watch_fact := _watchlist_fact(title, subject):
            return decision(*watch_fact)
        if development := formal_public_development(title, excerpt, subject=subject):
            return decision('direct', development.kind, development.passage, development.status)
        if disclosure := attributed_company_disclosure(title, subject):
            lane = 'direct' if disclosure.status == 'reported_inquiry' else 'digest'
            return decision(lane, disclosure.kind, disclosure.passage, disclosure.status)
        if development := watchlist_business_development(title, excerpt, subject):
            lane = 'direct' if development.kind == 'announced_material_investment' else 'digest'
            return decision(lane, development.kind, development.passage, development.status)
        if development := reported_company_development(title, subject):
            return decision('digest', development.kind, development.passage, development.status)
        if development := reported_supply_disruption(excerpt, subject):
            return decision('digest', development.kind, development.passage, development.status)
        watch_reason = outcomes[0]
        if not all(reason in {'watchlist_material_fact_missing', 'watchlist_price_only'} for reason in outcomes):
            return Decision('hold', topic, watch_reason)
    elif topic == 'market_news':
        if event := confirmed_market_event(title):
            return decision('digest', event.kind, title, event.status)
        if tariff_proposal(title) or _TARIFF_PROPOSAL_WITH_RATE.search(title):
            return decision('direct', 'formal_policy_proposal', title, 'proposal')
        if development := formal_public_development(title, excerpt, allow_budget=True):
            return decision('direct', development.kind, development.passage, development.status)
        if bulletin(row, excerpt):
            evidence = next((finding['excerpt'] for finding in finding_evidence(title, excerpt)), excerpt)
            return decision('direct', 'official_release_with_values', evidence)
        if market_has_material_fact(title, excerpt):
            evidence = next((part for part in clauses if market_has_material_fact(part, '')), title)
            return decision('direct', 'market_development', evidence)
        if _SECTOR_ACTION.search(title) and not _UNCERTAINTY.search(title):
            return decision('direct', 'sector_policy_action', title)
        if _TRADE_CONSULTATION.search(title) and not _UNCERTAINTY.search(title):
            return decision('digest', 'official_trade_consultation', title)
        for part in clauses:
            if _MACRO_FACT.search(part) and _RELEASE_PERIOD.search(part) and not _UNCERTAINTY.search(part):
                return decision('direct', 'measured_macro_release', part)
        for part in (title, *clauses):
            if reported_weekly_comparison(part):
                return decision('digest', 'reported_weekly_comparison', part, 'reported')
        if _AUTHORITY_FINDING.search(title):
            return decision('digest', 'attributed_regulatory_finding', title)
        if _LOCAL_CRIMINAL_NOTICE.search(title) and not _MARKET_CONNECTION.search(title + ' ' + excerpt):
            return Decision('hold', topic, 'local_case_without_market_subject')

    if topic in BROAD_TYPES:
        for part in clauses:
            for recognize in (rated_issuer_change, quantified_issuer_forecast):
                if development := recognize(part):
                    return decision('digest', development.kind, development.passage, development.status)
    if topic in BROAD_TYPES and verified_urgent_wire(row, title, excerpt):
        return Decision('direct', topic, 'confirmed_urgent_issuer_release', title, 'reported_action')
    if topic != 'watchlist_news' and (disclosure := attributed_company_disclosure(title)):
        lane = 'direct' if disclosure.status == 'reported_inquiry' else 'digest'
        return decision(lane, disclosure.kind, disclosure.passage, disclosure.status)
    if figures and figures.kind == 'published_monthly_sales':
        return decision('direct', figures.kind, figures.passage, figures.status)
    important, reason = source_importance(title, excerpt)
    if not important and reason in {'public_quality_opinion_or_promotion', 'public_quality_preview_or_recap'}:
        if _SUBSTANTIVE_QUOTE.search(title):
            return Decision('review', topic, 'source_assertion_needs_review')
        return Decision('hold', topic, reason)
    # A quote or index move needs its own documented reason; a large percent
    # or a mention in the model's interpretation cannot supply one.
    if (_PRICE_TABLE.search(title) or _CONTRACT_SETTLEMENT.fullmatch(title)) and not _RECAP_CONTEXT.search(title):
        return Decision('hold', topic, 'price_or_market_recap')
    if (reported_market_movement(title) and not has_detail and not _RECAP_CONTEXT.search(title)
            and not _ROUTINE_PRICE.search(title)):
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
        delay_status = regulatory_filing_delay_status(part)
        if delay_status and (topic != 'watchlist_news' or subject(part)):
            reason = ('expected_regulatory_filing_delay' if delay_status == 'expected_delay'
                      else 'reported_regulatory_filing_delay')
            return decision('digest', reason, part, delay_status)
        if _MONTHLY_SALES_TOTAL.search(part) and not (_UNCERTAINTY.search(part) or _RESULT_HEDGE.search(part)):
            if not matched or any(_notification_subject({**row, 'title': part}, ticker, name, watchlist=True)
                                  for ticker, name in matched):
                return decision('direct', 'actual_monthly_company_sales', part)
        if _REGULATORY_OUTCOME.search(part) and not _UNCERTAINTY.search(part):
            if topic != 'watchlist_news' or any(
                    _notification_subject({**row, 'title': part}, ticker, name, watchlist=True)
                    for ticker, name in matched):
                return decision('direct', 'named_regulatory_outcome', part)
    if topic != 'watchlist_news' and important and not _UNCERTAINTY.search(title):
        return decision('direct', 'material_company_event', title)
    if topic != 'watchlist_news' and (development := reported_company_development(title)):
        return decision('digest', development.kind, development.passage, development.status)
    findings = finding_evidence(title, excerpt)
    if findings and topic != 'watchlist_news':
        return decision('digest', 'report_with_source_finding', findings[0]['excerpt'])
    if topic != 'watchlist_news' and not _UNCERTAINTY.search(title):
        for part in clauses:
            if _FACT_CLAUSE.search(part) and _DETAIL.search(part) and not _UNCERTAINTY.search(part):
                return decision('digest', 'reported_development_with_detail', part)
        if topic == 'market_news' and provider == 'telegram_channels':
            from news_publication_review import wire_evidence
            if wire := wire_evidence(title, excerpt):
                return decision('digest', wire[0], title, wire[1])
        if topic in BROAD_TYPES and (evidence := review_evidence(title)):
            reason, status = evidence
            return decision('digest', reason, title, status)
    if topic == 'stock_news' and not excerpt and not _UNCERTAINTY.search(title):
        from news_bid_headlines import raised_bid
        increase = raised_bid(title)
        if increase and increase['partner']:
            return decision('digest', 'reported_joint_bid_increase', title)
    return Decision('review', topic, watch_reason or ('unconfirmed_development' if _UNCERTAINTY.search(title)
                                                   else 'material_change_not_established'))
