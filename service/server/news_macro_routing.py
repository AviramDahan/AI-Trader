"""Route macro releases by retained source, independent of editorial admission."""
import re

from news_events.macro_rules import _GDP_JURISDICTION
from news_quality import source_facts
from news_events.macro_rules import _MILLION_BARRELS, _RATE_PERCENT, _RELEASE_SUFFIX, reported_rate_decision


_COUNTRY = (
    r'(?:U\.?S\.?|United States|U\.?K\.?|United Kingdom|Britain|British|Euro\s*(?:Area|Zone)|'
    r'Japan(?:ese)?|China|Chinese|German(?:y)?|France|French|Ital(?:y|ian)|Spain|Spanish|'
    r'Canada|Canadian|Australia(?:n)?|New Zealand|Switzerland|Swiss|Sweden|Swedish|Norway|Norwegian|'
    r'India(?:n)?|Brazil(?:ian)?|Mexico|Mexican|South Korea(?:n)?|Israel(?:i)?|Turkey|Turkish|'
    r'Argentina|Venezuela|South Africa(?:n)?|Taiwan|Singapore|Hong Kong|Poland|Denmark|Netherlands|'
    r'Russia(?:n)?|Chile(?:an)?|Indonesia(?:n)?|Portugal|Portuguese|Ireland|Irish|Finland|Finnish|'
    r'Greece|Greek|Belgium|Belgian|Austria(?:n)?|Saudi Arabia|Saudi)'
)
_INDICATOR = (
    r'(?:CPI|PPI|PCE|GDP|PMI|ISM|consumer\s+price(?:s|\s+index)|producer\s+price(?:s|\s+index)|'
    r'inflation|unemployment|payrolls?|jobless claims|industrial production|'
    r'factory orders|(?:house|housing) prices|consumer confidence|trade balance|budget balance|'
    r'current account|economic growth|manufacturing index|federal budget|Treasury yields?|government bond yields?)'
)
_PERIOD = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
_EDITION = r'(?:core|headline|flash|final|preliminary|initial|continued|continuing)'
_SERIES = re.compile(
    rf'^(?:{_COUNTRY}\s+)?(?:{_PERIOD}\.?\s+)?(?:{_EDITION}\s+)?{_INDICATOR}\b', re.I)
# Keep calendar decorations and quarter labels local to retail releases.
# A company name or a mention later in a headline is not a release subject.
_RETAIL_SERIES = re.compile(
    r'^(?:[\U0001F1E6-\U0001F1FF]{2}\s*)?'
    rf"(?:(?:{_COUNTRY}|{_GDP_JURISDICTION})(?:['’]s)?(?:\s*[:–—-]\s*|\s+))?"
    rf'(?:(?:{_PERIOD}\.?|Q[1-4])(?:\s+20\d{{2}})?\s+)?'
    rf'(?:(?:{_EDITION}|advance(?: monthly)?|monthly)\s+)?retail sales\b'
    r'(?!,?\s+(?:Inc|Corp|Corporation|Ltd|Limited|LLC|PLC|Holdings|shares|stock)\b)', re.I)
_BANK = re.compile(
    r'^(?:the\s+)?(?:Fed(?:eral Reserve)?|FOMC|ECB|BoE|BoJ|BoC|RBA|RBNZ|SNB|PBOC|RBI|'
    r'Bank of (?:England|Japan|Canada|Korea|Israel)|European Central Bank|'
    rf'{_COUNTRY}(?:[\x27’]s)?\s+central bank|central bank of\s+{_COUNTRY})\b', re.I)
_CURRENCY = (
    r'(?:USD|EUR|GBP|JPY|CHF|AUD|NZD|CAD|CNY|CNH|SEK|NOK|ILS|INR|BRL|MXN|ZAR|KRW|TRY|'
    r'U\.?S\.? dollar|euro|sterling|pound|yen|franc|yuan|renminbi|rupee|shekel|peso|lira|krona|krone)'
)
_FX = re.compile(
    rf'^(?:(?:the\s+)?(?:{_COUNTRY}\s+)?{_CURRENCY}\s*[/–-]\s*{_CURRENCY}\b|'
    rf'(?:the\s+)?(?:{_COUNTRY}\s+)?{_CURRENCY}\s+(?:rises?|falls?|strengthens?|weakens?|'
    r'climbs?|drops?|slides?|gains?|trades?|extends?|outlook|forecast|exchange rate|fixing)\b|'
    r'(?:FX|forex|foreign exchange)\s*(?:market|outlook|forecast|rates?|:))', re.I)
_FORECAST = re.compile(
    rf'^(?:(?:{_COUNTRY}(?:[\x27’]s)?\s+(?:finance minister|ministry of finance|treasury|'
    r'government|statistics office)|IMF|International Monetary Fund|OECD|World Bank)\b)'
    rf'.{{0,125}}\b(?:{_INDICATOR}|retail sales|currency|exchange rate|interest rates?|economic outlook)\b', re.I)
_ISSUER_DEAL = re.compile(r'\b(?:acquisition|merger|takeover|ipo|stock listing)\b', re.I)
_PREFIX = re.compile(r'^\s*(?:[❗‼*\ufe0f]+\s*)?(?:(?:breaking|just in|update)\s*[:–—-]\s*)?', re.I)
_FORECAST_VALUE = re.compile(
    r'\b(?:sees?|forecasts?|expects?|projects?)\b[^;()]{0,135}?([+-]?\d+(?:\.\d+)?)\s*%', re.I)
_SHOWN_PERCENT = re.compile(r'(?<![\d.])([+-]?\d+(?:\.\d+)?)\s*%([\-−]?)')

# Wire services vary the order of the survey provider, country and stage.
# Match a release subject at the start of the original headline, not a keyword
# in the explanation of a stock move. Require a calendar/value boundary so a
# company named e.g. "French Manufacturing PMI Corporation" cannot match.
_FLAG = r'^(?:[\U0001F1E6-\U0001F1FF]{2}\s*)?'
_AREA = rf"(?:{_COUNTRY}|(?:S\.?\s*|South-)?Korea(?:n)?|Euro-Zone)(?:['’]s)?(?:\s*[:–—-]\s*|\s+)"
_SURVEY = r'(?:S&P Global|HCOB|Judo Bank|au Jibun Bank|Jibun Bank|Markit)'
_STAGE = r'(?:flash|prelim(?:inary)?|final)'
_WIRE_SERIES = re.compile(
    _FLAG + rf'(?:{_AREA})?(?:{_SURVEY}\s+(?:{_AREA})?)?'
    rf'(?:{_PERIOD}\.?(?:\s+20\d{{2}})?\s+)?(?:{_STAGE}\s+)?'
    rf'(?:(?:manufacturing|mfg\.?|services?|composite)\s+(?:{_STAGE}\s+)?PMI|'
    r'(?:(?:services|core|EU harmoni[sz]ed)\s+)?(?:CPI|HICP)|'
    r'(?:(?:total|adjusted)\s+)?trade balance|'
    r'(?:(?:seasonally adjusted|SA|NSA)\s+)?(?:unemployment|jobless) rate)\b'
    rf'(?=$|[:(]|\s+(?:[:(]|[+−-]?\d|(?:{_PERIOD}|{_STAGE}|actual|SA|NSA|YoY|MoM|Y/Y|M/M|'
    r'rises?|rose|falls?|fell|drops?|at)\b))', re.I)

# Some US flash wires shorten the provider to S&P or place the country
# after the series. Do not add bare S&P to the generic survey matcher:
# these variants need a US subject and a complete, unitless PMI reading.
_US = r'(?:U\.?S\.?|United States)'
_SP = r'S&P(?: Global)?'
_PMI_SECTOR = r'(?:services|manufacturing|composite)'
_FLASH = r'(?:flash|\(flash\))'
_FLASH_SERIES = rf'(?:flash {_PMI_SECTOR} PMI|{_PMI_SECTOR} (?:flash PMI|PMI {_FLASH}))'
_PMI_VALUE = r'(?:[0-9]{1,2}(?:\.[0-9]{1,4})?|100(?:\.0{1,4})?)'
_US_FLASH_PMI = re.compile(
    _FLAG + rf'(?:(?:{_US}:? {_SP}|{_SP} {_US}:?) {_FLASH_SERIES}|'
    rf'{_SP} (?:{_FLASH_SERIES} {_US}|{_PMI_SECTOR} PMI {_US} {_FLASH}))'
    rf'(?:\s*:\s*|\s+)(?:actual\b\s*:?\s*)?{_PMI_VALUE}'
    rf'(?:\s*\((?:(?:forecast|est\.?)\s+(?:{_PMI_VALUE}|[-–—])[,;]\s+)?'
    rf'(?:prev(?:ious)?\.?|prior)\s+{_PMI_VALUE}\))?' + _RELEASE_SUFFIX, re.I)

# Require a country and the reported value: a bare "International Trade
# Balance" or an issuer named for the series is not itself a release.
_WIRE_MONTH = rf'{_PERIOD}\.?(?:\s+20\d{{2}})?'
# Match the economic subject before any quoted value. A country elsewhere
# in a broker headline or part of a company name does not identify a release.
_TRADE_SUBJECT = (
    _FLAG + rf"(?P<country>{_COUNTRY}|NZ|Thailand|Thai|Taiwanese|Dutch)(?:['’]s)?(?:\s*[:–—-]\s*|\s+)"
    rf'(?:(?P<period>{_WIRE_MONTH})\s+)?'
    r'(?:(?P<stage>advance|preliminary|final|flash)\s+)?'
    r'(?:(?P<series>goods(?: and services)?|merchandise|international|services|total) trade|'
    r'trade(?: in (?P<sector>goods(?: and services)?|services))?) '
    r'(?P<type>balance|deficit|surplus)\b'
    rf'(?:\s+(?P<after>{_WIRE_MONTH})|\s*\((?P<bracket>{_WIRE_MONTH})\))?'
)
_NATIONAL_TRADE = re.compile(
    _TRADE_SUBJECT + r'(?=\s*:?\s*(?:(?:actual|at|stood at|(?:widen(?:s|ed)|narrow(?:s|ed)|'
    r'rose|fell|increased|decreased) to)\b\s*:?\s*)?'
    r'[+−-]?\s*(?:(?:USD|EUR|CAD|GBP|JPY|CHF|AUD|NZD|CNY|[$€£¥])\s*)?[+−-]?\d)', re.I)

_INTERNATIONAL_TRADE_BALANCE = re.compile(
    _FLAG + _AREA + rf'(?:{_WIRE_MONTH}\s+)?international trade balance\b'
    rf'(?:\s+{_WIRE_MONTH}|\s*\({_WIRE_MONTH}\))?'
    r'\s*:?\s*(?:actual\b\s*:?\s*)?(?:EUR\b\s*|€\s*)?[+−-]?\d', re.I)

_REPORTED_PERCENT = (
    rf'(?:\s*:\s*(?:actual\b\s*:?\s*)?|\s+actual\b\s*:?\s*){_RATE_PERCENT}'
    rf'(?:\s*\((?:(?:forecast|est\.?)\s+(?:{_RATE_PERCENT}|[-–—])[,;]\s+)?'
    rf'(?:prev(?:ious)?\.?|prior)\s+{_RATE_PERCENT}\))?' + _RELEASE_SUFFIX)

# The monthly survey reports expectations, not realized inflation. Do not
# add the phrase to _INDICATOR, which would also admit previews and opinions.
_AU_INFLATION_SURVEY = re.compile(
    r"^(?:🇦🇺\s*)?Australia(?:n|['’]s)?:? "
    rf'(?:{_WIRE_MONTH} consumer inflation expectations|'
    rf'consumer inflation expectations (?:{_WIRE_MONTH}|\({_WIRE_MONTH}\)))'
    + _REPORTED_PERCENT, re.I)

# "Expenditure GDP" puts the measure before the indicator, unlike the
# ordinary GDP series. Require a New Zealand quarterly print, not a mention.
_NZ_EXPENDITURE_GDP = re.compile(
    r'^(?:🇳🇿\s*)?(?:New Zealand|NZ):? (?:expenditure(?:[- ]based)? GDP|GDP expenditure) '
    r'(?:Q[o/]Q|\(Q[o/]Q\))' + _REPORTED_PERCENT, re.I)

# Match the whole reported EIA print, not oil commentary, private API
# estimates or multi-series recaps. Routing must not relax the separate
# publication gate's requirements for weekly comparisons.
_EIA_INVENTORY = re.compile(
    rf'^(?:🇺🇸\s*)?(?:{_US}:? )?EIA:? (?:weekly )?'
    r'(?:gasoline|distillates?|crude(?: oil| cushing)?|cushing crude(?: oil)?) '
    r'(?:inventories|stocks)(?: change)?'
    rf'(?:\s*:\s*(?:actual\b\s*:?\s*)?|\s+actual\b\s*:?\s*){_MILLION_BARRELS}'
    rf'(?:\s*\((?:(?:forecast|est\.?)\s+(?:{_MILLION_BARRELS}|[-–—])[,;]\s+)?'
    rf'(?:prev(?:ious)?\.?|prior)\s+{_MILLION_BARRELS}\))?' + _RELEASE_SUFFIX, re.I)

# Match only the MBA survey subjects with a reported percentage, never a lender or preview.
_MBA_PREVIOUS = rf'(?:prev(?:ious)?\.?|prior)\s*:?\s*{_RATE_PERCENT}'
_MBA_MORTGAGE = re.compile(
    _FLAG + r'(?:(?:U\.?S\.?|United States):?\s+)?MBA\s+'
    r'(?:mortgage applications(?:\s+(?:WoW|\(WoW\)))?|30[- ](?:yr|year) (?:fixed )?mortgage rate)'
    rf'(?:\s*:\s*|\s+)(?:actual\b\s*:?\s*)?{_RATE_PERCENT}'
    rf'(?:\s*\((?:forecast\s+(?:{_RATE_PERCENT}|[-–—]),\s+)?{_MBA_PREVIOUS}\)|\s+{_MBA_PREVIOUS})?'
    + _RELEASE_SUFFIX, re.I)

# Sovereign policy moves can be reported without the words "central bank".
# A commercial bank, company or tax/tariff rate is not that subject.
_RATE_MOVE = re.compile(
    _FLAG + rf'(?:{_COUNTRY}|Bank Indonesia)\s+(?:unexpectedly\s+)?'
    r'(?:hikes?|hiked|raises?|raised|cuts?|lowers?|lowered|holds?|held|keeps?|kept)\s+'
    r'(?:(?:its|the)\s+)?(?:(?:key|policy|benchmark)(?:\s+interest)?\s+|interest\s+)?rates?\b'
    r'(?=$|[,;:]|\s+(?:\d|(?:as|amid|again|unchanged|unexpectedly|after)\b|'
    r'in (?:an? )?(?:surprise|unexpected) move\b|for (?:the )?(?:first|second|third) time\b|'
    r'(?:at|to|by)\s+[+−-]?\d|to\s+(?:defend|support|protect|stabilize)\b))', re.I)

# Narrative Philippine decisions have no ACTUAL tuple or final rate in
# the title. Keep this out of _COUNTRY and the publication evidence rules:
# require either explicit interest rates or a named central bank as actor.
_PH_RATE_ACTION = r'(?:hikes|hiked|raises|raised|cuts?|lowers|lowered)'
_PH_RATE_MOVE = re.compile(
    r'^(?:🇵🇭\s*)?(?:the )?(?:'
    rf'Philippines {_PH_RATE_ACTION} (?:its )?interest rates? '
    r'(?:even as (?:the )?economy (?:keeps slowing|slows)|despite (?:a |the )?(?:prolonged )?economic slowdown)|'
    rf'Philippine central bank {_PH_RATE_ACTION} (?:its )?(?:(?:key|benchmark|policy) )?(?:interest )?rates? '
    r'(?:by [1-9][0-9]{0,2} (?:bps|basis points?)|for (?:a |the )?'
    r'(?:second|third|fourth|fifth|sixth) (?:straight|consecutive) meeting))'
    r'\.?' + _RELEASE_SUFFIX, re.I)

# Norges Bank Investment Management and issuer stories also begin with
# "Norges Bank". Require the central bank's own quantified annual forecasts
# and check any continuation bullets against the *same* metric.
_NORGES = re.compile(r'^(?:🇳🇴\s*)?Norges Bank:? ', re.I)
_PROJECTION_YEAR = r'20[0-9]{2}'
_PROJECTION_MONTH = r'(?:Mar(?:ch)?|Jun(?:e)?|Sep(?:t(?:ember)?)?|Dec(?:ember)?)\.?'
_NORGES_COMPARISON = (rf'(?:vs\.?|versus) (?:{_RATE_PERCENT} in {_PROJECTION_MONTH}|'
                      rf'{_PROJECTION_MONTH}:? {_RATE_PERCENT})')
_NORGES_LINE = re.compile(
    rf'(?:sees|forecasts|expects|projects) (?:(?P<lead>{_PROJECTION_YEAR}) )?'
    r'(?P<metric>mainland GDP growth|CPI[-‑]ATE(?: inflation)?)'
    rf'(?: (?:for|in) (?P<middle>{_PROJECTION_YEAR}))? (?:at |of )?{_RATE_PERCENT}'
    rf'(?: (?:for|in) (?P<tail>{_PROJECTION_YEAR}))?'
    rf'(?:,? {_NORGES_COMPARISON}| \((?:{_NORGES_COMPARISON}|{_PROJECTION_MONTH}: {_RATE_PERCENT})\))?\.?', re.I)


# Report subjects and published survey attributions, not stock commentary.
# Do not extend the jurisdiction set of the strict standalone wire parsers.
_AREA_NAME = rf"(?:{_COUNTRY}|{_GDP_JURISDICTION}|NZ)(?:['’]s)?"
_SALES = r'(?:(?:holiday|seasonal|domestic|new|total|national|monthly) ){0,2}(?:retail|auto|car|motor vehicle|vehicle) sales'
_CHANGE = r'(?:rises?|rose|grows?|grew|up|gain(?:ed|s)?|increase[ds]?|jump(?:ed|s)?|falls?|fell|drop(?:ped|s)?|down|decline[ds]?|slip(?:ped|s)?|surge[ds]?|climb(?:ed|s)?)'
_REPORTED_SALES = re.compile(
    _FLAG + r'(?:(?:[A-Z][\w&.-]+ (?:SpendingPulse|survey|report))[: ]+)?'
    rf'{_AREA_NAME}[: ]+(?:{_WIRE_MONTH} )?{_SALES}\s*:?\s*(?:{_CHANGE} |actual )?(?:by )?[+−-]?\d', re.I)
_MEASURE = re.compile(
    _FLAG + rf'(?:{_AREA_NAME}[: ]+)?(?:{_WIRE_MONTH} )?(?:'
    r'personal (?:income and outlays|consumption expenditures(?: price index)?)|'
    r'(?:import|export) price(?:s| index)|building permits|pending home sales|housing starts|'
    r'mainland GDP|GDP mainland Norway|GfK (?:German |Germany )?consumer (?:confidence|climate)|'
    r'(?:Univ\.?|University) (?:of )?Michigan (?:consumer )?(?:sentiment|inflation expectations))\b'
    r'(?! (?:Corp|Inc|Holdings|Stock|shares|LLC|Ltd)\b)', re.I)
_BANK_FORECAST = re.compile(
    _FLAG + r'(?:the )?(?:Bundesbank|Banque de France|Bank of Italy|Banca d[’\x27]Italia|'
    r'Bank of France|Swiss government|SECO|Swiss economic experts)\b.{0,90}'
    r'\b(?:inflation|interest rates?|GDP|economic growth|growth forecast|economic outlook)\b', re.I)
_ENERGY_PRINT = re.compile(
    _FLAG + rf'(?:{_US} )?(?:(?:ICE |NYMEX )?(?:WTI|Brent)(?: crude)?(?: oil)?(?: futures)? '
    rf'(?:settle[sd]?|trade[sd]?|{_CHANGE})\b.{{0,50}}(?:\$\d|\d+(?:\.\d+)? (?:cents|dollars)|\d%)|'
    r'EIA:? (?:weekly )?(?:natural gas|natgas) (?:storage|inventories|stocks|change)\b'
    r'(?=.{0,65}\bBCF\b)(?=.{0,100}\d))', re.I)
_POLICY = re.compile(
    _FLAG + rf'(?:{_US} )?(?:(?:Fed(?:eral Reserve)? (?:funds |rate )?futures|'
    r'(?:traders|markets) (?:now )?(?:price in|see|expect)\b.{0,45}Fed)\b.{0,90}\b(?:cuts?|hikes?|bps|rates?)\b|'
    r'(?:Treasury|government|Ministry of Finance) (?:buys? back|repurchases?|bond buyback|buyback of)\b'
    r'.{0,80}\b(?:bonds?|debt|notes?|securities|Treasur(?:y|ies))\b)', re.I)


def norges_projection(title, excerpt):
    """Identify one annual series, never an actual or a deduplication key."""
    title = _PREFIX.sub('', ' '.join(title.split())).replace('−', '-')
    actor = _NORGES.match(title)
    if not actor or len(excerpt) >= 2000:
        return None
    body = _PREFIX.sub('', ' '.join(excerpt.split())).replace('−', '-') if excerpt else title
    body = re.sub(r' \(@[A-Za-z0-9_]+\)$', '', body)
    lines = re.split(r' [-•] ', body)
    if title.casefold() not in (lines[0].casefold(), body.casefold()):
        return None
    lines[0] = lines[0][actor.end():]
    metric = None
    last_year = None
    for line in lines:
        match = _NORGES_LINE.fullmatch(line.removesuffix('|FJ').rstrip())
        if not match:
            return None
        years = [int(match[key]) for key in ('lead', 'middle', 'tail') if match[key]]
        if len(years) != 1 or (last_year and years[0] != last_year + 1):
            return None
        last_year = years[0]
        current = match['metric'].lower().replace('‑', '-').removesuffix(' inflation')
        if metric and metric != current:
            return None
        metric = current
    return metric


# Bind the percentage to the national output forecast, never to issuer sales.
_GDP_OUTLOOK = re.compile(
    rf"^(?:(?:[\w.-]+ ){{1,4}}(?:says|expects|forecasts|projects) )?"
    rf"(?:the )?{_AREA_NAME} (?:(?:[\w.-]+ ){{0,3}}(?:says|expects|forecasts|projects) )?"
    r"(?:annual |real )?(?:GDP|gross domestic product) (?:growth )?"
    r"(?:(?:is |was )?(?:expected|projected|forecast) (?:to |at )?|will |could |of )?"
    r"(?:(?:reach|total) (?:about )?\$[\d,.]+ (?:trillion|billion),? (?:with )?growth of |"
    r"(?:be|reach|grow|expand|rise|increase)(?: by)? )?(?:about |around |roughly )?([+-]?\d+(?:\.\d+)?)%", re.I)


def missing_forecast_percent(original, translated):
    from decimal import Decimal

    if '−' in original and norges_projection(original, ''):
        original = original.replace('−', '-')
    if (match := _GDP_OUTLOOK.match(_PREFIX.sub('', ' '.join(original.split()))) or
            _FORECAST_VALUE.search(original.split('(', 1)[0])) and is_macro_story({'title': original}):
        expected = Decimal(match[1])
        shown = _SHOWN_PERCENT.findall(translated.replace('−', '-'))
        if not any((-abs(Decimal(value)) if trailing else Decimal(value)) == expected
                   for value, trailing in shown):
            return match[1]
    return None


def forecast_number_preserved(original, translated):
    return missing_forecast_percent(original, translated) is None


def _standalone_release(pattern, title, excerpt):
    """Telegram retains the first line as the title and the full post as the excerpt."""
    if not pattern.fullmatch(title):
        return False
    body = _PREFIX.sub('', ' '.join(excerpt.split())).replace('−', '-')
    body = re.sub(r'(?:^|\s)\(@[A-Za-z0-9_]+\)$', '', body)
    if not body:
        return True
    # Permit a repeated headline, comparisons or relay decoration, but not
    # another series, an estimate or commentary on line 2.
    if not body.casefold().startswith(title.casefold()):
        body = title + ' ' + body
    return bool(pattern.fullmatch(body))


# Short calendar tickers lack an ACTUAL label. Only accept full, unit-bearing
# releases, never forward-looking commentary or a second story in the body.
_SHORT_PRINT = re.compile(
    _FLAG + rf'(?:Dutch unemployment rate {_WIRE_MONTH}:? {_RATE_PERCENT}|'
    rf'Philippines? central bank (?:holds?|keeps?|leaves?) (?:its )?(?:interest |policy )?rates? at {_RATE_PERCENT}|'
    rf'Mainland Norway GDP Q[1-4](?: 20\d{{2}})?:? [+-]?\d+(?:\.\d+)?%|'
    rf'(?:{_US} )?EIA (?:crude oil|gasoline|distillate) inventories {_MILLION_BARRELS}|'
    rf'(?:NY Fed|New York Fed|{_US}) (?:standing repo facility|SRF|reverse repo)[: ]+'
    r'\$\d+(?:\.\d+)?\s*(?:million|billion|bn|mln|m|b))' + _RELEASE_SUFFIX, re.I)


# Aggregate weekly assets, not an issuer, fund product or rate forecast.
_FUND_AMOUNT = r'\$\d+(?:,\d{3})*(?:\.\d+)?\s*(?:trillion|billion|million|bln|mln|tn|bn|mn|[tbm])'
_WEEKLY_MONEY_FUNDS = re.compile(
    r'(?:ICI:\s*)?(?:total )?(?:U\.?S\.? )?money market fund(?:s| assets) '
    rf'(?:rose|fell|grew|increased|decreased|declined) (?:by )?{_FUND_AMOUNT}(?: to {_FUND_AMOUNT})? '
    r'(?:for|in) (?:the )?week (?:ended|ending) (?:Wednesday,? )?'
    rf'{_PERIOD}\.? (?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?(?:,? 20\d{{2}})?'
    r'(?:\s*[-–—]\s*(?:ICI|Investment Company Institute))?\.?(?:\s*\|FJ)?', re.I)


_BILL = re.compile(r"US ([1-9]\d?)[ -]Week (?:Treasury )?Bill Auction", re.I)


def bill_auction_copy(title, excerpt):
    term = _BILL.fullmatch(title)
    if not term or not excerpt.startswith(title + '\n'):
        return None
    figures = re.fullmatch(
        r'High Yield (-?\d+(?:\.\d+)?)%\s+Bid-to-cover (\d+(?:\.\d+)?)\s+'
        r'Sells \$(\d+(?:\.\d+)?) (bln|mln)\s+Awards (\d+(?:\.\d+)?)% of bids at high(?:\|FJ)?',
        excerpt[len(title):].strip(), re.I)
    if not figures or float(figures[5]) > 100:
        return None
    rate, ratio, amount, scale, awarded = figures.groups()
    unit = 'מיליארד' if scale.lower() == 'bln' else 'מיליון'
    return (f'מכרז שטרי אוצר אמריקאיים ל־{term[1]} שבועות בתשואה מרבית של {rate}%. '
            f'נמכרו {amount} {unit} דולר. יחס הביקוש להיצע היה {ratio}. '
            f'בתשואה המרבית הוקצו {awarded}% מההצעות.')


# A policy action by a public authority, not a company's tariff exposure.
_IMPORT_DUTY = re.compile(
    rf"^(?:(?:{_COUNTRY}|White House|European Commission|Trump)(?: government)?(?:\s*:\s*|\s+))"
    r"(?:(?:(?:I |we )?(?:have |has )?(?:just )?signed (?:documents|an order|a decree) imposing)"
    r"|imposes?|announces?|imposed|announced) (?:a |an )?\d+(?:\.\d+)?% (?:import )?tariffs? on "
    r"(?:imports?\b|(?:[\w-]+ ){1,5}imports?\b)", re.I)


_REGIONAL_PMI = re.compile(
    rf'(?P<country>{_AREA_NAME}) (?P<area>[A-Z][A-Z.-]*(?: [A-Z][A-Z.-]*){{0,2}}) '
    rf'PMI[ :]+ACTUAL (?P<actual>{_PMI_VALUE}) \((?:FORECAST (?P<forecast>{_PMI_VALUE}), )?'
    rf'(?:PREVIOUS|PRIOR) (?P<prior>{_PMI_VALUE})\)(?: \$MACRO)?(?:\|FJ)?', re.I)


def regional_pmi(title):
    m = _REGIONAL_PMI.fullmatch(_PREFIX.sub('', ' '.join(title.split())))
    if not m or re.search(r'\b(?:inc|company|corp|stock|shares|bank|group|ltd|plc|fund|index|target|may|not)\b',
                          m['area'], re.I):
        return None
    return m


def pmi_identity(facts):
    from decimal import Decimal
    title = ' '.join(facts['title'].split())
    if ' '.join(facts['source_excerpt'].split()) not in ('', title):
        return None
    if m := regional_pmi(title):
        # Consensus estimates are provider-specific. Preserve the chosen source
        # intact and keep revised actuals and revised previous prints distinct.
        return ('pmi', m['country'].lower().replace('.', ''), m['area'].casefold(),
                *(str(Decimal(m[k]).normalize()) for k in ('actual', 'prior')))
    return None


def is_macro_story(row):
    facts = source_facts(row)
    title = _PREFIX.sub('', ' '.join(facts['title'].split()))
    from news_fed_survey import survey_print
    from news_events.macro_rules import reported_activity_release

    from news_auction_wire import auction_copy
    from news_commodity_units import settlement_copy
    from news_claim_context import fiscal_action
    from news_output_series import output_copy
    if _GDP_OUTLOOK.match(title) or output_copy(facts) or fiscal_action(title, routing=True):
        return True
    if auction_copy(facts) or settlement_copy(facts):
        return True
    from news_inventory_print import inventory_print, narrative_inventory
    if (not facts['source_excerpt'].strip() or facts['source_excerpt'].strip() == facts['title'].strip()) and narrative_inventory(title):
        return True
    if inventory_print(title, facts['source_excerpt']) or survey_print(title) or regional_pmi(title):
        return True
    # The admission grammar accepts free-form publisher names. Require a
    # national subject and the metric immediately after it for topic routing.
    if (re.match(_FLAG + rf'{_AREA_NAME} (?:industrial production|(?:business|consumer) confidence index|'
                 r'(?:services|manufacturing|composite) PMI)\b', title, re.I)
            and reported_activity_release(title)):
        return True
    if _IMPORT_DUTY.match(title):
        return True
    if re.fullmatch(rf"{_COUNTRY}(?:['’]s)? (?:local |regional )?state-owned (?:enterprises|companies) "
                    r"(?:scrap|cancel|postpone) (?:[$€£]\d+(?:\.\d+)?\s*(?:bn|billion|million|mn) )?"
                    r"(?:in )?bond (?:sales|offerings|issuance)", title, re.I):
        return True
    if _BILL.fullmatch(title) or _WEEKLY_MONEY_FUNDS.fullmatch(title):
        return True
    if _standalone_release(_SHORT_PRINT, title, facts['source_excerpt']):
        return True
    # Issuer-specific sales measured in a country are not national releases.
    if ((_RETAIL_SERIES.match(title) or _REPORTED_SALES.match(title))
            and re.search(r'\bsales\b[^;:]{0,65}\b(?:at|for|by)\s+(?![+-]?\d|year\b|month\b|quarter\b)[A-Z][\w&.-]+', title)):
        return False
    if (_SERIES.search(title) or _RETAIL_SERIES.search(title)
            or (_BANK.search(title) and not _ISSUER_DEAL.search(title))
            or _FX.search(title) or _FORECAST.search(title)):
        return True
    if not _ISSUER_DEAL.search(title) and any(rule.match(title) for rule in (
            _REPORTED_SALES, _MEASURE, _BANK_FORECAST, _ENERGY_PRINT, _POLICY)):
        return True
    from news_macro_release_groups import parse
    from news_macro_bulletins import releases
    from news_events.macro_rules import reported_liquidity_operation
    if reported_liquidity_operation(title):
        return True

    wire_title = title.replace('−', '-')
    return bool(_WIRE_SERIES.search(title) or _US_FLASH_PMI.fullmatch(title)
                or _NATIONAL_TRADE.match(title) or _INTERNATIONAL_TRADE_BALANCE.search(title)
                or _standalone_release(_AU_INFLATION_SURVEY, wire_title, facts['source_excerpt'])
                or _standalone_release(_NZ_EXPENDITURE_GDP, wire_title, facts['source_excerpt'])
                or _standalone_release(_EIA_INVENTORY, wire_title, facts['source_excerpt'])
                or norges_projection(facts['title'], facts['source_excerpt'])
                or _MBA_MORTGAGE.fullmatch(wire_title)
                or _RATE_MOVE.search(title) or _PH_RATE_MOVE.fullmatch(title) or reported_rate_decision(title)
                or parse(title, facts['source_excerpt']) or releases(title, facts['source_excerpt']))


def enabled():
    from operation_mode import news_only
    from telegram_topics import thread_id_for_event

    return news_only() and thread_id_for_event('macro_news') is not None


def notice_is_macro(conn, notice):
    """Use the exact retained source version of standalone general news."""
    kind = notice['event_type']
    prefixes = {'market_news': 'market-news', 'stock_news': 'stock-news'}
    parts = notice['dedupe_key'].split(':')
    if (kind not in prefixes or len(parts) not in (3, 4) or parts[0] != prefixes[kind]
            or not parts[1].isdigit() or len(parts[1]) > 18):
        return False
    row = conn.execute('SELECT title,source_facts_json,content_hash FROM scanner_news WHERE id=?',
                       (int(parts[1]),)).fetchone()
    return bool(row and (row['content_hash'] or 'v1') == parts[2] and is_macro_story(dict(row)))
