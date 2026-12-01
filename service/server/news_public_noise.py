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


def public_noise_reason(row):
    """Identify document stubs, scheduled appearances and explicit editorial formats."""
    title = str(row.get('title') or '').strip()
    if row.get('provider') == 'sec_edgar' and row.get('source_kind') == 'filing_metadata':
        if _FORM_PREFIX.search(title) or _FORM_SUFFIX.search(title):
            return 'public_news_sec_ownership_metadata'
    if _CONFERENCE_NOTICE.search(title):
        return 'public_news_conference_notice'
    if _OPINION.search(title):
        return 'public_news_opinion_format'
    if _RESEARCH_AD.search(title) or _RESEARCH_CATALOG.search(title):
        return 'public_news_research_catalog'
    return None
