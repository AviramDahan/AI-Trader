"""Narrow exclusions for generic public news with no underlying event."""
import re

_OWNERSHIP_FORM = r'(?:[345]|144|(?:SC |SCHEDULE )?13[DG]|13F-(?:HR|NT))(?:/A)?'
_FORM_PREFIX = re.compile(rf'^{_OWNERSHIP_FORM}\s+[-–—]\s+', re.I)
_FORM_SUFFIX = re.compile(rf'(?:\s+[—–]\s+SEC\s+|\s+SEC\s+FORM\s+){_OWNERSHIP_FORM}\s*$', re.I)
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
    if _CONFERENCE_NOTICE.search(title):
        reason = 'public_news_conference_notice'
    elif _OPINION.search(title):
        reason = 'public_news_opinion_format'
    elif _RESEARCH_AD.search(title) or _RESEARCH_CATALOG.search(title):
        reason = 'public_news_research_catalog'
    else:
        return None

    from news_quality import source_facts
    from news_report_routing import has_financial_values, has_reported_results

    excerpt = row.get('source_excerpt') or source_facts(row)['source_excerpt']
    if has_reported_results(title, excerpt) and has_financial_values(title, excerpt):
        return None
    return reason
