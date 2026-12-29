"""Keep USD procurement amounts tied to the financial role stated in the wire."""
import re
from decimal import Decimal

from news_analyst_routing import CONTROLS


_CONTRACT = re.compile(r'\b(?:contracts?(?! (?:dispute|litigation|lawsuit|breach)\b)|'
                       r'(?:supply|services?|procurement|framework) agreements?)\b', re.I)
_AWARD = re.compile(r'\b(?:wins?|won|lands?|secures?|secured|signs?|signed|awards?|awarded|'
                    r'receives?|received|granted|worth|valued|ceiling|maximum|up to|obligated)\b', re.I)
_SCALE = {'k': 1000, 'thousand': 1000, 'אלף': 1000,
          'm': 10**6, 'mn': 10**6, 'million': 10**6, 'מיליון': 10**6,
          'b': 10**9, 'bn': 10**9, 'billion': 10**9, 'מיליארד': 10**9}
_MONEY = re.compile(
    r'(?<![\d.,])(?:(?P<usd>(?<![a-z])(?:us)?\$|\busd\b)\s*)?'
    r'(?P<value>\d{1,3}(?:,\d{3})+|\d+)(?P<fraction>\.\d+)?'
    r'(?:[\s-]*(?P<scale>' + '|'.join(_SCALE) + r')\b)?'
    r'(?:\s*(?P<unit>דולר(?:ים)?|(?:us )?dollars?|usd|\$)(?!\w))?(?![\d.,]\d)', re.I)
_REPAIR = ('Preserve the exact contract amount and its role. Use עד or תקרה for a ceiling, '
           'specify contingent options, and distinguish the amount committed at award from total value. '
           'Do not infer guaranteed payment or an unreported limit.')
_UNRELATED = re.compile(r'\b(?:revenue|sales|profit|market cap|backlog|stock price|'
                        r'[וה]?(?:הכנסות|מכירות|רווח|צבר ההזמנות|שווי השוק|מחיר המניה))\b', re.I)


def _roles(before, after):
    # Stop at the next amount. Post-modifiers must describe this value, not
    # introduce a second one (e.g. "$10M obligated, with a ceiling of $80M").
    roles = set()
    if (re.search(r'\b(?:up to|as much as|not to exceed|maximum|ceiling|capped at|'
                  r'[ובל]{0,2}עד|[ובלכה]{0,2}תקר[הת]|לכל היותר|מרבית?|מקסימלית?)\b', before)
            or re.match(r'\s*(?:(?:(?:is|represents|constitutes) (?:a |the )?|contract )?(?:ceiling|maximum)|לכל היותר)\b', after)):
        roles.add('limit')
    if (re.search(r'\b(?:potential(?:ly)?|could (?:reach|total)|may reach|'
                  r'פוטנציאלי[ת]?|עשוי[ה]? להגיע|יכול[ה]? להגיע)\b', before)
            or re.match(r'\s*(?:potential (?:value|total)|פוטנציאלי[ת]?)\b', after)):
        roles.add('potential')
    if (re.search(r'\b(?:options?|[ובהל]{0,2}אופצי(?:ה|ות))\b', before)
            or re.match(r'[\s,(]*(?:(?:with|including|if|plus) (?:all )?options?|'
                        r'(?:contract )?(?:value )?including (?:all )?options?|'
                        r'(?:כולל|עם|לרבות|אם ימומשו|במימוש) (?:כל )?ה?אופציות)\b', after)):
        roles.add('options')
    if (re.search(r'\b(?:obligat(?:ed|ion|ions)|committed|[והב]{0,2}תחייב(?:ות|ה|ו)?|'
                  r'הוקצ[וה]|מוקצ(?:ה|ים))\b', before)
            or re.match(r'\s*(?:(?:is |was |will be |has been )?(?:obligated|committed)|'
                        r'הוקצ[וה]|התחייב[וה]?)\b', after)):
        roles.add('committed')
    if (re.search(r'\b(?:(?<!not )(?<!no )guaranteed|[וה]{0,2}מובטח(?:ת|ים|ות)?|תקבל|ישולמו|שולמו|תשלום ודאי)\b', before)
            or re.match(r'\s*(?:guaranteed|מובטח(?:ת|ים|ות)?)\b', after)):
        roles.add('guaranteed')
    return roles


def _values(text):
    text = CONTROLS.sub('', text or '').lower().replace('־', '-')
    for sentence in re.split(r'[;!?\n]|\.\s+', text):
        amounts = [m for m in _MONEY.finditer(sentence) if m['usd'] or m['unit']]
        for i, m in enumerate(amounts):
            left = amounts[i - 1].end() if i else 0
            right = amounts[i + 1].start() if i + 1 < len(amounts) else len(sentence)
            before = sentence[left:m.start()].rsplit(',', 1)[-1][-85:]
            after = sentence[m.end():right][:65]
            if i + 1 < len(amounts):
                after = after.partition(',')[0]
            if i:
                before = re.split(r'\b(?:and|with|plus)\b', before)[-1]
            if _UNRELATED.search(before):
                continue
            amount = Decimal(m['value'].replace(',', '') + (m['fraction'] or ''))
            yield amount * _SCALE.get(m['scale'], 1), _roles(before, after)


def contract_feedback(title, excerpt, text):
    """Preserve title contract amounts and any restrictions attached to them."""
    if not (_CONTRACT.search(title) and _AWARD.search(title)):
        return None
    evidence = {}
    mandatory = set()
    for amount, roles in _values(title):
        if roles or re.search(r'\bcontracts?\b', title, re.I):
            mandatory.add(amount)
        evidence.setdefault(amount, set()).update(roles)
    body = list(_values(excerpt))
    if not body and len(evidence) == 1:
        # Explicit reference to the one quoted amount, not another clause
        # about a separate contract or the issuer's general prospects.
        ref = re.search(r'\b(?:this|that|the) (?:amount|value|figure|sum) '
                        r'(?:is|represents) (?:a |the )?(ceiling|maximum|potential value)\b',
                        excerpt or '', re.I)
        if ref:
            next(iter(evidence.values())).add('potential' if ref[1].lower().startswith('potential') else 'limit')
    for amount, roles in body:
        # A wire headline may omit a restriction explicit in its excerpt.
        evidence.setdefault(amount, set()).update(roles)
    if not evidence:
        return None
    if (re.search(r'\b[וה]{0,2}מובטח(?:ת|ים|ות)?\b', text)
            and not any('guaranteed' in roles for roles in evidence.values())):
        return _REPAIR
    for amount, roles in _values(text):
        mandatory.discard(amount)
        if amount not in evidence:
            return _REPAIR
        required = evidence[amount]
        if 'options' in required and 'options' in roles:
            # Explicit contingency conveys the potential nature of the total.
            required = required - {'potential'}
            roles = roles - {'potential'}
        if roles != required:
            return _REPAIR
    return _REPAIR if mandatory else None
