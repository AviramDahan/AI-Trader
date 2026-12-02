"""Exact, deterministic releases from the BEA's published source material."""
import re
from urllib.parse import urlsplit


GDP_URL = re.compile(r'/news/20\d{2}/gdp-(?:advance|second|third)-estimate(?:-and-corporate-profits)?-[a-z0-9-]+')
PCE_URL = re.compile(r'/news/20\d{2}/personal-income-and-outlays-[a-z]+-20\d{2}')
GDP = re.compile(
    r'^Real gross domestic product \(GDP\) (?P<direction>increased|decreased) at an annual rate of '
    r'(?P<value>\d{1,2}(?:\.\d{1,2})?) percent in the (?P<quarter>first|second|third|fourth) quarter of '
    r'(?P<year>20\d{2})\b', re.I)
PCE = re.compile(
    r'From the same month one year ago, the PCE price index for (?P<month>[A-Za-z]+) '
    r'(?P<direction>increased|decreased) (?P<value>\d{1,2}(?:\.\d{1,2})?) percent\s*\. '
    r'Excluding food and energy, the PCE price index (?P<core_direction>increased|decreased) '
    r'(?P<core>\d{1,2}(?:\.\d{1,2})?) percent from one year ago\s*\.', re.I)
QUARTERS = dict(first='1', second='2', third='3', fourth='4')
MONTHS = dict(zip(
    'january february march april may june july august september october november december'.split(),
    'ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר'.split()))
ESTIMATES = {'advance':'אומדן ראשון', 'second':'אומדן שני', 'third':'אומדן שלישי'}


def release_kind(url):
    try:
        parts = urlsplit(url or '')
    except ValueError:
        return None
    if parts.scheme != 'https' or parts.netloc not in {'www.bea.gov', 'bea.gov'}:
        return None
    if GDP_URL.fullmatch(parts.path):
        return 'gdp'
    if PCE_URL.fullmatch(parts.path):
        return 'pce'
    return None


def pce_evidence(url, page_text):
    """Keep only the matching annual price-index paragraph from the official page."""
    matches = list(PCE.finditer(' '.join(page_text.split())))
    return matches[0][0] if len(matches) == 1 and _pce_identity(url, matches[0]) else ''


def _pce_identity(url, match):
    month = match['month'].lower()
    return month in MONTHS and urlsplit(url).path.rsplit('-', 2)[-2] == month


def _signed(match, value, direction):
    return ('−' if match[direction].lower() == 'decreased' else '') + match[value] + '%'


def bulletin(row, excerpt):
    """Return Hebrew labels and the exact official values without inference."""
    if row.get('provider') == 'ecb':
        from news_ecb_release import bulletin as ecb_bulletin

        return ecb_bulletin(row, excerpt)
    if row.get('provider') != 'bea':
        return None
    url = row.get('url') or ''
    kind = release_kind(url)
    if kind == 'gdp' and (match := GDP.match(excerpt or '')):
        path = urlsplit(url).path
        stage = path.split('/gdp-', 1)[1].split('-', 1)[0]
        quarter, year = QUARTERS[match['quarter'].lower()], match['year']
        ordinal = quarter + {'1': 'st', '2': 'nd', '3': 'rd', '4': 'th'}[quarter]
        if not path.endswith(f'{ordinal}-quarter-{year}'):
            return None
        return (f'ארה״ב · תמ״ג לרבעון {quarter} של {year} · {ESTIMATES[stage]}',
                f'שינוי ריאלי בקצב שנתי {_signed(match, "value", "direction")}')
    if kind == 'pce' and (match := PCE.fullmatch(excerpt or '')) and _pce_identity(url, match):
        return (f'ארה״ב · מדד מחירי PCE · {MONTHS[match["month"].lower()]} {urlsplit(url).path.rsplit("-", 1)[1]}',
                f'שנתי {_signed(match, "value", "direction")} · ליבה {_signed(match, "core", "core_direction")}')
    return None
