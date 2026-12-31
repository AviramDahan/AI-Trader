"""Narrow exclusions for generic public news with no underlying event."""
import re

_OWNERSHIP_FORM = r'(?:[345]|144|(?:SC |SCHEDULE )?13[DG]|13F-(?:HR|NT))(?:/A)?'
_FORM_PREFIX = re.compile(rf'^{_OWNERSHIP_FORM}\s+[-–—]\s+', re.I)
_FORM_SUFFIX = re.compile(rf'(?:\s+[—–]\s+SEC\s+|\s+SEC\s+FORM\s+){_OWNERSHIP_FORM}\s*$', re.I)
_PERIODIC_INDEX_TITLE = re.compile(
    r'(?:10-[KQ]|ARS|DEF 14A|DEFA14A)\s+-\s+[^\n]{1,200}\s+\(\d{10}\)\s+\(Filer\)', re.I)
_PERIODIC_INDEX_SUMMARY = re.compile(
    r'Filed:\s*\d{4}-\d{2}-\d{2}\s+AccNo:\s*\d{10}-\d{2}-\d{6}\s+Size:\s*\d+(?:\.\d+)?\s+[KMG]B', re.I)
_CONFERENCE_NOTICE = re.compile(
    r'\b(?:to (?:participate|present|speak) (?:at|in)|announces? (?:its )?(?:participation|attendance))\b'
    r'.{0,140}\b(?:conference|summit|investor day)\b', re.I)
_OPINION = re.compile(
    r'\b(?:should (?:you|investors) (?:buy|sell|hold)|is .{1,65} (?:stock )?a (?:buy|sell)|'
    r'buy the dip|how much .{0,70}investment .{0,85}would be worth|'
    r'here.s how much .{0,80}would be worth|prediction:\s|'
    r'history says (?:what (?:comes|came) next|this is what happens next))\b', re.I)
_RESEARCH_AD = re.compile(
    r'\b(?:market (?:intelligence |research |analysis (?:and strategy outlook )?)?report|'
    r'market analysis and strategy outlook report)\b.{0,135}\b(?:forecast to|capitalize on|capture the|'
    r'featur(?:es|ing) profiles|market size|trends and forecast)\b', re.I)
_RESEARCH_CATALOG = re.compile(
    r'^(?:global|worldwide)\s.{1,140}\bmarket\b.{0,50}\breport\s*[-–—]?\s*20\d{2}\s+edition\b', re.I)
_RELAY_BRANDING = re.compile(r'(?:\s+\$[A-Z][A-Z0-9.-]{0,14})*\s*\|FJ\s*$', re.I)
_MARKET_SCORE = re.compile(
    r'^(?:(?:CNN|CBOE)\s+)?fear\s*(?:&|and)\s*greed\s+index\s*:\s*'
    r'\d{1,3}(?:\.\d+)?\s*/\s*100(?:\s*[-–—]\s*(?:extreme )?(?:fear|greed|neutral))?[.!]?$', re.I)
_EVENT_LOGISTICS = re.compile(
    r'^[^.,:;!?]{1,155}\b(?:interview|keynote|presentation|speech|hearing|conference)\b'
    r'(?: on [^.,:;]{3,45})?\s+(?:begins?|ends?|resumes?|wraps? up)[.!]?$'
    r'|^[^.,:;!?]{1,105}\b(?:ends?|ended)\s+(?:his |her |the )?(?:presentation|keynote|speech),\s+'
    r'(?:leaves?|left)\s+(?:the )?stage(?: at [^.,:;]{3,80})?[.!]?$'
    r'|^[^.,:;!?]{1,115}\b(?:has arrived|arrives?|arrived)\s+(?:at|on|to)\s+'
    r'(?:(?:the )?(?:conference|summit|investor day)|capitol hill)[.!]?$', re.I)
_WATCH_LIST = re.compile(r'^stocks\s+to\s+watch(?:\s+recap)?\s*:\s*(?P<body>[^:;!?]{3,190})[.!]?$', re.I)
_LIST_NAME = re.compile(r'(?:\$?[A-Z][A-Z0-9.-]{0,9}|[A-Z][\w&-]*(?:[ \t]+(?:[A-Z][\w&-]*|&)){0,4})')
_LIST_ACTION = re.compile(
    r'\b(?:as|after|because|amid|with|on news|wins?|loses?|cuts?|raises?|'
    r'announces?|reports?|sues?|files?|approval|acquisition|agreement|results|guidance|bankruptcy|'
    r'recalls?|investigation|lawsuit|halts?|default)\b|\d\s*(?:%|bps\b)', re.I)
_REPORTED_CHANGE = re.compile(
    r'\b(?:approved|rejected|announced|reported|confirmed|disclosed|opened|'
    r'issued)\b.{0,90}\b(?:results|approval|rate|contract|investigation|transaction|guidance)\b'
    r'|\b(?:raised|cut|increased|reduced)\s+(?:its |the )?(?:guidance|rates?|dividend)\b', re.I)
_INVESTMENT_HYPOTHETICAL = re.compile(
    r"^(?:if you invest(?:ed)?|here['’]s how many shares of|how much would you need to invest in)\b"
    r".{2,200}\b(?:need|would|could|to generate|to receive|to earn)\b.{0,80}"
    r"(?:dividends?|be worth|a month|a year|by 20\d{2})\s*[.!?]?$", re.I)
_INCOME_TEASER = re.compile(
    r"(?:^|[.!?;–—]\s+)here['’]s how many shares\b.{0,150}"
    r"\b(?:passive income|dividend income|(?:yearly|annual|monthly) dividends?)\b", re.I)
_DIVIDEND_STREAK = re.compile(
    r'\b(?:rais(?:e[sd]?|ing)|grow[sn]?|increas(?:e[sd]?|ing)|hiked|paid)\b'
    r'.{0,45}\bdividends?\b.{0,45}\b[0-9]+\s+(?:(?:straight|consecutive)\s+years|years\s+in\s+a\s+row)\b', re.I)
_NEW_DIVIDEND_TERMS = re.compile(
    r'\b(?:declar(?:es?|ed)|announc(?:es?|ed)|approv(?:es?|ed)|rais(?:es?|ed)|'
    r'cuts?|reduc(?:es?|ed)|suspends?|suspended)\b[^.!?;]{0,65}\bdividends?\b'
    r'[^!?;]{0,80}(?:(?:\$|€|£)\s*\d+(?:\.\d+)?\s+per\s+share|'
    r'\b(?:ex-dividend|record date|payable on)\b)', re.I)
_CURRENT_PAYOUT = re.compile(
    r'\b(?:announces?|declares?|declared|raises?|increases?|cuts?|suspends?)\b.{0,65}'
    r'\b(?:quarterly|monthly|annual|special|cash)\s+dividend\b', re.I)
_PROMOTIONAL_CATALOG = re.compile(
    r'^.{2,100}\b(?:global|worldwide)\s+strategic\s+business\s+report\s+20\d{2}\s*:\s*'
    r'(?:secure share|capitalize on|capture the|market outlook)\b', re.I)


def _routine_format(title):
    title = _RELAY_BRANDING.sub('', title).strip()
    if _MARKET_SCORE.fullmatch(title):
        return 'public_news_market_score_snapshot'
    if _EVENT_LOGISTICS.fullmatch(title) and not _REPORTED_CHANGE.search(title):
        return 'public_news_event_logistics'
    if (match := _WATCH_LIST.fullmatch(title)) and not _LIST_ACTION.search(match['body']):
        names = match['body'].rstrip('.').split(',')
        if len(names) >= 2 and all(_LIST_NAME.fullmatch(name.strip()) for name in names):
            return 'public_news_symbol_roundup'
    if _INVESTMENT_HYPOTHETICAL.fullmatch(title):
        return 'public_news_investment_hypothetical'
    if _PROMOTIONAL_CATALOG.search(title):
        return 'public_news_promotional_catalog'
    return None


def ownership_filing_stub(row):
    """Detect document metadata reserved for the specialist ownership path."""
    if row.get('provider') != 'sec_edgar' or row.get('source_kind') != 'filing_metadata':
        return False
    title = str(row.get('title') or '').strip()
    return bool(_FORM_PREFIX.search(title) or _FORM_SUFFIX.search(title))


def public_noise_reason(row):
    """Classify known low-value formats at the publication boundary."""
    if ownership_filing_stub(row):
        return 'public_news_sec_ownership_metadata'
    title = str(row.get('title') or '').strip()
    from news_event_timing import secondary_recap_reason, supplier_bankruptcy_subject
    from news_quality import source_facts

    from news_fiscal_context import unanchored_result
    retained = source_facts(row)['source_excerpt']
    direct = row.get('source_excerpt')
    excerpt = direct if isinstance(direct, str) else retained
    from news_headline_roles import ambiguous_gap
    # A column about takeover speculation does not establish negotiations.
    # Keep direct reporting and confirmed disclosures on their usual path.
    if (re.search(r"\b(?:takeover|buyout|acquisition) (?:talk|rumou?rs?|speculation)\b", title, re.I)
            and re.search(r"\b(?:winner|loser|here['’]s why|could benefit|what if|who benefits)\b", title, re.I)):
        return 'public_news_speculative_deal_opinion'
    if ambiguous_gap(title) and all((v or '').strip() in ('', title) for v in (excerpt, retained)):
        return 'public_news_unspecified_gap_metric'
    if unanchored_result(title, excerpt, retained):
        return 'public_news_unanchored_financial_recap'
    if supplier_bankruptcy_subject(title) == '':
        return 'public_news_indirect_bankruptcy_subject'
    if row.get('provider') in {'yahoo_priority', 'scanner_yahoo'}:
        if reason := secondary_recap_reason(row, title, excerpt, retained_excerpt=retained):
            return reason
    if (row.get('provider') == 'sec_edgar' and row.get('source_kind') == 'filing_metadata'
            and _PERIODIC_INDEX_TITLE.fullmatch(title)):
        from news_quality import source_facts

        excerpt = source_facts(row)['source_excerpt'].strip()
        direct = str(row.get('source_excerpt') or '').strip()
        if _PERIODIC_INDEX_SUMMARY.fullmatch(excerpt) and (not direct or direct == excerpt):
            return 'public_news_sec_index_only'
    if (teaser := _INCOME_TEASER.search(title)) and not _CURRENT_PAYOUT.search(title[:teaser.start()]):
        return 'public_news_investment_hypothetical'
    if _DIVIDEND_STREAK.search(title):
        from news_quality import source_facts

        excerpt = row.get('source_excerpt') or source_facts(row)['source_excerpt']
        if not any(_NEW_DIVIDEND_TERMS.search(text) for text in (title, excerpt)):
            return 'public_news_dividend_history_without_new_terms'
    from news_source_signals import noise
    from news_quality import source_facts

    if noise(title):
        excerpt = row.get('source_excerpt') or source_facts(row)['source_excerpt']
        if reason := noise(title, excerpt):
            return reason
    if _CONFERENCE_NOTICE.search(title):
        reason = 'public_news_conference_notice'
    elif _OPINION.search(title):
        reason = 'public_news_opinion_format'
    elif _RESEARCH_AD.search(title) or _RESEARCH_CATALOG.search(title):
        reason = 'public_news_research_catalog'
    else:
        from news_copy import has_source_detail
        from news_quality import source_facts

        reason = _routine_format(title)
        if not reason:
            return None
        excerpt = row.get('source_excerpt') or source_facts(row)['source_excerpt']
        return reason if not has_source_detail(title, excerpt) else None

    from news_quality import source_facts
    from news_report_routing import has_financial_values, has_reported_results

    excerpt = row.get('source_excerpt') or source_facts(row)['source_excerpt']
    if has_reported_results(title, excerpt) and has_financial_values(title, excerpt):
        return None
    return reason
