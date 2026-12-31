"""Shared presentation for translated news facts and explanations."""
import re
import unicodedata

from news_analyst_routing import CONTROLS

_TYPOGRAPHY = str.maketrans({
    '\u200b': None, '\u200c': None, '\u200d': None, '\ufeff': None,
    '’': "'", '‘': "'", '׳': "'", '“': '"', '”': '"', '״': '"',
    '：': ':', '！': '!', '？': '?', '．': '.',
})
_SENTENCE_END = re.compile(r'[.!?]+(?=\s|$)')
_HEBREW_WORD = re.compile(r'[א-ת]{3,}')
_TIME_WORDS = {'יום', 'לילה', 'שבוע', 'חודש', 'רבעון', 'שנה', 'פעם'}
_RELAY_TAIL = re.compile(r'\s*(?:\(@[A-Za-z0-9_]+\)|https?://\S+)\s*$', re.I)
_SOURCE_LABEL = re.compile(r'^\s*(?:source|read more)\s*:\s*$', re.I)
_RELAY_CREDIT = re.compile(
    r'@[a-zA-Z0-9_]{4,32}|[🔴🟢🔵]?\s*Source:\s*'
    r'(?:@[a-zA-Z0-9_]{4,32}|[\w -]{1,48} (?:Terminal|Channel))', re.I)


def without_relay_credits(excerpt):
    """Ignore only contiguous standalone credits at the end of a Telegram post."""
    lines = excerpt.splitlines()
    while lines:
        tail = lines[-1].strip()
        if tail and not _RELAY_CREDIT.fullmatch(tail):
            break
        if tail.startswith('@'):
            # A handle completing a preceding clause may itself be the news.
            previous = next((s.strip() for s in reversed(lines[:-1]) if s.strip()), '')
            if not (_RELAY_CREDIT.fullmatch(previous) or previous.endswith(('.', '!', '?'))):
                break
        lines.pop()
    return '\n'.join(lines).strip()


def _headline_words(text):
    plain = unicodedata.normalize('NFC', CONTROLS.sub('', text).translate(_TYPOGRAPHY))
    plain = re.sub(r'[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]', '', plain)
    plain = re.sub(r'\s*([,:])\s*', r'\1 ', plain)
    return plain.strip().rstrip('.!?').split()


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


def broken_minutes(original, title, summary=''):
    """Do not repair a dangling clause by inventing its ending."""
    if not re.search(r'\b(?:minutes (?:of|from) (?:the )?|(?:meeting|fed|fomc|policy|bank) minutes\b)', original or '', re.I):
        return False
    if any(line and not isinstance(line, str) for line in (title, summary)):
        return True
    return any(re.search(r'(?:…|\.{3}|[,;:—–-]|\s(?:של|או|את|כי|אשר|אולם|אבל|לפי|על פי|בגלל|and|or|of|the))$',
                         (line or '').strip(), re.I) for line in (original, title, summary))


def complementary_text(title, text, *other_shown):
    """Remove repeated display copy without using similarity to infer meaning."""
    text = CONTROLS.sub('', str(text or '')).strip()
    references = [str(value).strip() for value in (title, *other_shown) if value]
    if not text or not references:
        return text

    def repeats(candidate):
        return any(_same_headline(reference, candidate) for reference in references)

    lines = []
    for line in text.splitlines():
        if not line.strip():
            lines.append(line)
            continue
        if repeats(line):
            continue
        # Only remove a complete repeated sentence. An added clause in the
        # same sentence can change timing, uncertainty or a reported figure.
        for boundary in reversed(list(_SENTENCE_END.finditer(line))):
            if repeats(line[:boundary.end()]):
                line = line[boundary.end():].lstrip()
                break
        if line:
            lines.append(line)
            references.append(line)
    return '\n'.join(lines).strip()


def has_source_detail(title, excerpt):
    """An exact headline echo, source label or relay link adds no fact."""
    text = excerpt.strip()
    while match := _RELAY_TAIL.search(text):
        text = text[:match.start()].rstrip()
    if text and _SOURCE_LABEL.fullmatch(text.splitlines()[-1]):
        text = '\n'.join(text.splitlines()[:-1])
    return bool(complementary_text(title, text))
