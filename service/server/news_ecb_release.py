"""Read the official summary bullets for recurring ECB release types."""
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from news_official_macro import MONTHS


_RATE_TITLE = re.compile(r'Euro area bank interest rate statistics:\s*([a-z]+) (20\d{2})', re.I)
_EURO_TITLE = re.compile(r'ECB publishes (?:a |its )?(?:new )?digital euro progress report', re.I)
_PATHS = {
    'rates': r'/+press/stats/mfi/html/ecb\.mir\d{4}~[0-9a-f]{10}\.en\.html',
    'digital_euro': r'/+press/pr/date/20\d{2}/html/ecb\.pr\d{6}~[0-9a-f]{10}\.en\.html',
}
_MOVEMENT = (r'(?:(?P<{side}_direction>increased|decreased|rose|fell) by (?P<{side}_bps>\d{{1,3}}) basis points? to'
             r'|(?:remained |was |stayed )?(?:broadly )?unchanged at) (?P<{side}_rate>\d{{1,2}}(?:\.\d{{1,3}})?)\s*%')
_RATES = re.compile(
    r'Composite cost-of-borrowing indicator for new loans to corporations ' + _MOVEMENT.format(side='corp')
    + r';\s*(?:the )?indicator for new loans to households for house purchase ' + _MOVEMENT.format(side='home')
    + r'\s*\.?', re.I)
_PILOT = re.compile(
    r'\bpilot (?:due |scheduled |set )?(?:to start|to begin|starting) in the (first|second) half of (20\d{2})\b',
    re.I)


def release_kind(title):
    if _RATE_TITLE.fullmatch(title):
        return 'rates'
    if _EURO_TITLE.fullmatch(title):
        return 'digital_euro'
    return None


def release_url(url, kind):
    parts = urlsplit(url)
    if (parts.scheme != 'https' or parts.netloc != 'www.ecb.europa.eu' or parts.query or parts.fragment
            or not re.fullmatch(_PATHS[kind], parts.path)):
        raise ValueError('ecb_release_url_not_verified')
    return 'https://www.ecb.europa.eu/' + parts.path.lstrip('/')


class _ReleaseHighlights(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_main = False
        self.tag = None
        self.buffer = []
        self.headlines = []
        self.bullets = []

    def handle_starttag(self, tag, attrs):
        if tag == 'main':
            self.in_main = True
        elif self.in_main and tag in {'h1', 'li'}:
            self.tag = tag
            self.buffer = []

    def handle_endtag(self, tag):
        if tag == 'main':
            self.in_main = False
            self.tag = None
        elif tag == self.tag:
            text = ' '.join(''.join(self.buffer).split())
            (self.headlines if tag == 'h1' else self.bullets).append(text)
            self.tag = None

    def handle_data(self, data):
        if self.in_main and self.tag:
            self.buffer.append(data)


def _fact(kind, text):
    return _RATES.fullmatch(text) if kind == 'rates' else _PILOT.search(text)


def release_evidence(title, kind, document):
    parser = _ReleaseHighlights()
    parser.feed(document)
    parser.close()
    if parser.headlines != [' '.join(title.split())]:
        raise ValueError('ecb_release_identity_not_verified')
    matches = {line for line in parser.bullets if len(line) <= 500 and _fact(kind, line)}
    if len(matches) != 1:
        raise ValueError('ecb_release_facts_not_verified')
    return matches.pop()


def _rate(match, side):
    rate = match[side + '_rate'] + '%'
    direction = match[side + '_direction']
    if not direction:
        return rate + ' (ללא שינוי מהותי)'
    change = 'עלייה' if direction.lower() in {'increased', 'rose'} else 'ירידה'
    bps = match[side + '_bps']
    return f'{rate} ({change} של {bps} נ״ב)'


def bulletin(row, excerpt):
    title = row.get('title') or ''
    kind = release_kind(title)
    if not kind or not (match := _fact(kind, excerpt or '')):
        return None
    try:
        release_url(row['url'], kind)
    except (KeyError, ValueError):
        return None
    if kind == 'rates':
        month, year = _RATE_TITLE.fullmatch(title).groups()
        if month.lower() not in MONTHS:
            return None
        return (f'גוש האירו · ריבית על הלוואות חדשות · {MONTHS[month.lower()]} {year}',
                f'הלוואות לעסקים {_rate(match, "corp")} · משכנתאות {_rate(match, "home")}')
    half = 'הראשונה' if match[1].lower() == 'first' else 'השנייה'
    return ('ה־ECB פרסם דוח התקדמות על האירו הדיגיטלי',
            f'הפיילוט מתוכנן להתחיל במחצית {half} של {match[2]}.')
