"""Short source-backed analyst notices; no inference, scoring or routing."""
import re
import unicodedata

from news_analyst_routing import CONTROLS

_INVISIBLE_SEPARATORS = str.maketrans('', '', '\u200b\u200c\u200d\ufeff')
_HEBREW_WORD = re.compile(r'[א-ת]{3,}')
_TIME_WORDS = {'יום', 'לילה', 'שבוע', 'חודש', 'רבעון', 'שנה', 'פעם'}


def _headline_words(text):
    plain = unicodedata.normalize('NFC', text.translate(_INVISIBLE_SEPARATORS))
    return plain.rstrip('.!?').split()


def _same_headline(title, candidate):
    left, right = _headline_words(title), _headline_words(candidate)
    if left == right:
        return True
    if len(left) != len(right) or len(left) < 5:
        return False
    differences = [(a, b) for a, b in zip(left, right) if a != b]
    if len(differences) != 1:
        return False
    shorter, longer = sorted(differences[0], key=len)
    # Only a single definite-article variation in otherwise identical text.
    # Dates, numbers, negations and new clauses must remain visible.
    return (_HEBREW_WORD.fullmatch(shorter) is not None and shorter not in _TIME_WORDS
            and longer == 'ה' + shorter)


def _clear_target_comparison(text):
    if not re.search(r'מחיר(?:י)?\s+ה?יעד|יעד\s+(?:המחיר|מחיר)', text):
        return text
    return re.sub(r'(\d[\d,.]*\s+דולר)\s+מתוך\s+(\d[\d,.]*\s+דולר)',
                  r'\1 (לעומת \2 קודם)', text)


def complementary_text(title, summary):
    """Remove a duplicate leading headline while preserving all added facts."""
    summary = CONTROLS.sub('', str(summary or '')).strip()
    title = CONTROLS.sub('', str(title or '')).strip()
    if not title or not summary:
        return summary
    if _same_headline(title, summary):
        return ''
    leading, _, remaining = summary.partition('\n')
    if remaining and _same_headline(title, leading):
        return remaining.lstrip()
    return re.sub(r'^'+re.escape(title.rstrip('.!?'))+r'[.!?](?:\s+|$)', '', summary, count=1)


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
    parts = ['📊 '+_clear_target_comparison(title)]
    if tickers:
        parts.append('מניות: '+tickers)
    summary = complementary_text(title, summary)
    if summary:
        parts.append(_clear_target_comparison(summary))
    return parts
