"""Point-valued Fed survey prints. Routing does not confer publication eligibility."""
import re

from news_copy import has_source_detail
from news_events.macro_rules import _RELEASE_NUMBER
from news_macro_release_groups import MONTHS

_DISTRICTS = {
    'boston': 'בבוסטון', 'new york': 'בניו יורק', 'ny': 'בניו יורק',
    'philadelphia': 'בפילדלפיה', 'philly': 'בפילדלפיה', 'cleveland': 'בקליבלנד',
    'richmond': 'בריצ׳מונד', 'atlanta': 'באטלנטה', 'chicago': 'בשיקגו',
    'st. louis': 'בסנט לואיס', 'st louis': 'בסנט לואיס', 'minneapolis': 'במיניאפוליס',
    'kansas city': 'בקנזס סיטי', 'kc': 'בקנזס סיטי', 'dallas': 'בדאלאס',
    'san francisco': 'בסן פרנסיסקו',
}
_DISTRICT = '|'.join(map(re.escape, _DISTRICTS))
_MONTH = (r'Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|'
          r'Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?')
_METRICS = {
    'business': (r'(?:mfg\.?|manufacturing) (?:bus\.?|business)(?: activity)? (?:index|survey)',
                 'מדד הפעילות העסקית בתעשייה'),
    'manufacturing': (r'(?:mfg\.?|manufacturing)(?: activity| composite)? (?:index|survey)',
                      'מדד הפעילות בתעשייה'),
    'services': (r'services?(?: sector)?(?: activity)? (?:index|survey)', 'מדד הפעילות בשירותים'),
    'national': (r'national activity index', 'מדד הפעילות הלאומית'),
    'outlook': (r'business outlook survey', 'סקר התחזית העסקית'),
}
_SERIES = '|'.join(f'(?P<{name}>{pattern})' for name, (pattern, _) in _METRICS.items())
_PRINT = re.compile(
    r'(?:[❗‼*] *)?(?:(?:breaking|just in|update)[:–—-] *)?(?:🇺🇸 *)?(?:U\.?S\.? )?'
    rf'(?:(?:(?P<district>{_DISTRICT}) (?:Fed|Federal Reserve)|Federal Reserve Bank of (?P<bank>{_DISTRICT}))'
    rf"(?:['’]s)? (?P<series>{_SERIES})|(?P<empire>(?:(?:NY|New York) Fed )?Empire State "
    rf"Manufacturing (?:Index|Survey)))(?: \((?P<month>{_MONTH})\))?"
    rf' *:? *actual\b *:? *(?P<actual>{_RELEASE_NUMBER}) *\('
    rf'(?:(?:forecast|est(?:imate)?\.?) (?P<forecast>{_RELEASE_NUMBER}|[-–—])[,;] *)?'
    rf'(?:previous|prev\.?|prior) (?P<previous>{_RELEASE_NUMBER})\)(?: \$MACRO)?(?: *\|FJ)?', re.I)


def survey_print(title):
    text = ' '.join((title or '').replace('\ufe0f', '').replace('−', '-').split())
    return _PRINT.fullmatch(text)


def survey_copy(row, facts):
    if row.get('provider') != 'telegram_channels' or row.get('scope') != 'market':
        return None
    match = survey_print(facts['title'])
    if not match or has_source_detail(facts['title'], facts['source_excerpt']):
        return None
    if match['empire']:
        heading = 'מדד הייצור אמפייר סטייט של הפד בניו יורק'
    else:
        location = _DISTRICTS[(match['district'] or match['bank']).lower()]
        label = next(label for key, (_, label) in _METRICS.items() if match[key])
        heading = f'{label} של הפד {location}'
    if match['month']:
        heading += ' · ' + MONTHS[match['month'][:3].lower()]
    fields = ['בפועל ' + match['actual']]
    if match['forecast'] and match['forecast'] not in '-–—':
        fields.append('צפי ' + match['forecast'])
    fields.append('קודם ' + match['previous'])
    return heading + ': ' + ' · '.join(fields)
