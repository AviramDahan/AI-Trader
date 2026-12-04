"""Short source-backed analyst notices; no inference, scoring or routing."""
from decimal import Decimal
import re

from news_analyst_routing import CONTROLS
from news_copy import complementary_text

_AMOUNT = r'\d[\d,]*(?:\.\d+)?'
_CURRENCY = r'דולר(?:ים)?|אירו|ליש[״"]ט|שקלים'
_TARGET_COMPARISON = re.compile(
    rf'(?:ל[-־]\s*)?(?P<new>{_AMOUNT})\s+(?P<unit>{_CURRENCY})\s+מתוך\s+'
    rf'(?P<old>{_AMOUNT})\s+(?P=unit)(?=\W|$)')


def clear_target_comparison(text):
    if not re.search(r'מחיר(?:י)?\s+ה?יעד|יעד\s+(?:המחיר|מחיר)', text):
        return text

    def compare(match):
        old, new = (Decimal(match[name].replace(',', '')) for name in ('old','new'))
        direction = 'עלייה' if new > old else 'ירידה' if new < old else 'ללא שינוי'
        return f'מ־{match["old"]} ל־{match["new"]} {match["unit"]} ({direction})'

    return _TARGET_COMPARISON.sub(compare, text)


def compact_parts(title, summary, tickers=''):
    """Keep the headline and complementary translated facts verbatim.

    Omit repeated headline text, never guess which free-form summary clauses
    contain a firm, rating, target or caveat. Boilerplate and interpretation are
    removed by callers at their known template boundaries. License credits and
    publication times are appended separately by the existing caller.
    """
    title = CONTROLS.sub('', str(title or '')).strip()
    summary = CONTROLS.sub('', str(summary or '')).strip()
    if not title:
        title, summary = summary, ''
    parts = ['📊 '+clear_target_comparison(title)]
    if tickers:
        parts.append('מניות: '+tickers)
    summary = complementary_text(title, summary)
    if summary:
        parts.append(clear_target_comparison(summary))
    return parts
