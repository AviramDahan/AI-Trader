"""Filing-backed Telegram notices for ownership and issuer repurchases."""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
import json
import os
import re
import unicodedata
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from telegram_presentation import telegram_text, utf16_length
from telegram_topics import SEC_ACTIVITY_EVENT_TYPES, thread_id_for_event


BENEFICIAL_FORMS = {'SCHEDULE 13D', 'SCHEDULE 13D/A', 'SCHEDULE 13G', 'SCHEDULE 13G/A'}


def _number(value):
    if not re.fullmatch(r'\d{1,17}(?:\.\d{1,10})?', str(value)):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and 0 <= result <= Decimal('1e16') else None


def _label(value, limit=120):
    return ' '.join(''.join(c for c in str(value or '') if not unicodedata.category(c).startswith('C')).split())[:limit]


def _reported_percent(value):
    value = (value or '').strip()
    percent = _number(value)
    if percent is None:
        # EDGAR 13G allows explanatory text in this field. Accept the leading
        # value only when the rest does not introduce a second holding.
        match = re.fullmatch(
            r'(\d{1,3}(?:\.\d{1,10})?)\s*%(?:\s*\(approximately\s+\d{1,3}(?:\.\d{1,10})?%\))?[^%]*',
            value, re.I)
        percent = _number(match[1]) if match else None
    return percent if percent is not None and percent <= 100 else None


def parse_beneficial_ownership(raw, form, issuer_cik):
    if (form not in BENEFICIAL_FORMS or len(raw) > 2_000_000 or b'\x00' in raw
            or re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b', raw, re.I)):
        raise ValueError('invalid_beneficial_ownership_xml')
    family = form.split()[-1].split('/')[0].lower()
    root = ET.fromstring(raw)
    namespace, separator, root_name = root.tag.rpartition('}')
    if (not separator or root_name != 'edgarSubmission'
            or namespace.lower() != '{http://www.sec.gov/edgar/schedule' + family):
        raise ValueError('unexpected_beneficial_ownership_root')
    namespace += separator
    for node in root.iter():
        if node.tag.startswith(namespace):
            node.tag = node.tag[len(namespace):]
    if root.findtext('headerData/submissionType', '').strip().upper() != form:
        raise ValueError('beneficial_ownership_form_mismatch')
    header = root.find('formData/coverPageHeader')
    if header is None:
        raise ValueError('missing_ownership_cover_page')
    cik = (header.findtext('issuerInfo/issuerCIK') or header.findtext('issuerInfo/issuerCik') or '').strip()
    if not cik.isascii() or not cik.isdigit() or cik.zfill(10) != issuer_cik:
        raise ValueError('issuer_cik_mismatch')
    is_13d = family == '13d'
    reported = datetime.strptime(header.findtext(
        'dateOfEvent' if is_13d else 'eventDateRequiresFilingThisStatement', '').strip(), '%m/%d/%Y').date()
    path = 'formData/reportingPersons/reportingPersonInfo' if is_13d else 'formData/coverPageHeaderReportingPersonDetails'
    percent_field = 'percentOfClass' if is_13d else 'classPercent'
    persons = []
    for person in root.findall(path):
        name = _label(person.findtext('reportingPersonName'))
        percent = _reported_percent(person.findtext(percent_field))
        if name and percent is not None:
            item = {'name': name, 'percent': _display_number(percent)}
            if item not in persons:
                persons.append(item)
    if not persons:
        raise ValueError('ownership_percent_not_available')
    return {'reported_date': reported.isoformat(), 'security': _label(header.findtext('securitiesClassTitle')),
            'persons': persons[:5], 'additional_person_count': max(0, len(persons) - 5)}


def reported_buyback(payload, job):
    """Select one exact filing's current USD cash-flow period, including YTD."""
    accepted = datetime.fromisoformat(job['accepted_at'].replace('Z', '+00:00')).date()
    if job['form'].endswith('/A'):
        return None  # There is no verified period-to-amendment link in this route.
    rows = payload
    for field in ('facts', 'us-gaap', 'PaymentsForRepurchaseOfCommonStock', 'units', 'USD'):
        rows = rows.get(field) if isinstance(rows, dict) else None
    if not isinstance(rows, list):
        return None
    periods = {}
    for row in rows:
        if not isinstance(row, dict) or row.get('accn') != job['accession'] or row.get('form') != job['form']:
            continue
        try:
            start, end = date.fromisoformat(row['start']), date.fromisoformat(row['end'])
        except (KeyError, ValueError, TypeError):
            continue
        duration = (end - start).days
        valid_duration = 350 <= duration <= 380 if job['form'] == '10-K' else 60 <= duration <= 300
        value = _number(row.get('val'))
        if valid_duration and 0 <= (accepted - end).days <= 120 and value is not None:
            periods.setdefault((end, duration), set()).add(value)
    if not periods:
        return None
    end, duration = max(periods)
    values = periods[(end, duration)]
    if len(values) != 1 or not (value := next(iter(values))):
        return None
    return {'start': (end - timedelta(days=duration)).isoformat(), 'end': end.isoformat(),
            'usd_paid': format(value, 'f')}


def destination(event_type, accepted_at, now):
    from sec_intelligence import killed, mode

    if event_type not in SEC_ACTIVITY_EVENT_TYPES or mode() != 'paper' or killed():
        return None
    if os.getenv('STOCK_SCANNER_TELEGRAM_ENABLED', '').lower() != 'true':
        return None
    try:
        accepted = datetime.fromisoformat(accepted_at.replace('Z', '+00:00'))
        cutoff = datetime.fromisoformat(os.environ['SEC_ACTIVITY_TOPICS_NOT_BEFORE'].replace('Z', '+00:00'))
        hours = min(24, max(1, int(os.getenv('SEC_INTELLIGENCE_PUBLIC_MAX_AGE_HOURS', '6'))))
        if accepted < cutoff or not timedelta(0) <= now - accepted <= timedelta(hours=hours):
            return None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    thread = thread_id_for_event(event_type)
    if thread is not None and any(thread_id_for_event(other) == thread
                                  for other in SEC_ACTIVITY_EVENT_TYPES - {event_type}):
        return None
    return thread


def _display_number(value):
    rendered = format(value, ',f')
    return rendered.rstrip('0').rstrip('.') if '.' in rendered else rendered


OFFICER_TITLES = {
    'ceo': 'מנכ״ל (CEO)',
    'chief executive officer': 'מנכ״ל (CEO)',
    'cfo': 'סמנכ״ל כספים (CFO)',
    'chief financial officer': 'סמנכ״ל כספים (CFO)',
    'coo': 'סמנכ״ל תפעול (COO)',
    'chief operating officer': 'סמנכ״ל תפעול (COO)',
    'cto': 'סמנכ״ל טכנולוגיה (CTO)',
    'chief technology officer': 'סמנכ״ל טכנולוגיה (CTO)',
    'president': 'נשיא החברה',
}


def _owner_description(owner):
    roles = []
    if owner.get('officer') is True:
        title = _label(owner.get('officer_title'), 60)
        roles.append(OFFICER_TITLES.get(title.casefold(), title) or 'נושא משרה')
    if owner.get('director') is True:
        roles.append('חבר דירקטוריון')
    if owner.get('ten_percent') is True:
        roles.append('בעל החזקה מעל 10%')
    if other := _label(owner.get('other_relationship'), 60):
        roles.append(other)
    role = _label(', '.join(roles), 110) if roles else 'תפקיד לא צוין בדיווח'
    return f'{_label(owner.get("name"), 90)} · {role}'


def _purchase_size(tx, quantity):
    """Share of the direct post-trade holding reported for this row."""
    post_shares = _number(tx.get('post_shares'))
    if (len(tx.get('owners', [])) != 1 or tx.get('ownership') != 'D'
            or not post_shares or post_shares < quantity):
        return 'גודל רכישה לא זמין'
    tiers = ((1, 'קטנה מאוד'), (5, 'קטנה'), (15, 'בינונית'), (30, 'גדולה'))
    with localcontext() as context:
        context.prec = 60
        numerator = quantity * 100
        score, label = next(((i, label) for i, (cutoff, label) in enumerate(tiers, 1)
                             if numerator < post_shares * cutoff), (5, 'גדולה מאוד'))
        percent = numerator / post_shares
        shown = _display_number(percent.quantize(Decimal('.01')))
        if percent < Decimal('.01'):
            shown = 'פחות מ־0.01'
        elif Decimal(shown.replace(',', '')) != percent:
            shown = f'כ־{shown}'
    return f'גודל רכישה {score}/5 · {label} · {shown}% מההחזקה הישירה המדווחת לאחר העסקה'


def _insider_text(transactions, accepted):
    selected = {}
    for tx in transactions:
        code = tx.get('transaction_code')
        if code not in {'P', 'S'} or tx.get('acquired_disposed') != ('A' if code == 'P' else 'D'):
            continue
        if tx.get('table') != 'non_derivative' or not re.search(
                r'(?:common|ordinary|class [a-z] (?:share|stock))', tx.get('security', ''), re.I):
            continue
        quantity, price = _number(tx.get('shares')), _number(tx.get('price'))
        try:
            traded = date.fromisoformat(tx.get('transaction_at', ''))
        except (ValueError, TypeError):
            continue
        if not quantity or traded > accepted:
            continue
        if not any(_label(owner.get('name')) for owner in tx.get('owners', [])):
            continue
        key = (tuple(sorted(o['cik'] for o in tx['owners'])), traded, tx['security'], code, quantity, price)
        selected.setdefault(key, tx)
    lines = []
    last_seller = None
    for key, tx in selected.items():
        _, traded, _, code, quantity, price = key
        action = 'רכישה' if code == 'P' else 'מכירה'
        owners = [_owner_description(o) for o in tx['owners'] if _label(o.get('name'))]
        owner_line = '\n'.join(owners[:3])
        if len(tx['owners']) > 1:
            owner_line = 'מדווחים במשותף\n' + owner_line
            if len(owners) > 3:
                owner_line += f'\nועוד {len(owners) - 3} מדווחים'
        # Multiple execution prices for the same seller are common on Form 4.
        # Keep separate lots, prices and dates. Never infer a combined holding.
        seller = (key[0], owner_line, traded, tx['security'], tx.get('ownership')) if code == 'S' else None
        if seller and seller == last_seller:
            owner_line = 'אותו מדווח' if len(tx['owners']) == 1 else 'אותם מדווחים'
        last_seller = seller
        qualifier = ' · תוכנית 10b5-1 דווחה' if tx.get('plan_10b5_1') is True else ''
        price_text = f' × {_display_number(price)} למניה' if price else ''
        line = f'• {action} · {traded.isoformat()}{qualifier}\n{owner_line}\n{_display_number(quantity)} מניות{price_text}'
        if price:
            with localcontext() as context:
                context.prec = 60
                line += f' · שווי לפי המחיר המדווח {_display_number(quantity * price)} במטבע הדיווח'
        if code == 'P':
            line += '\n' + _purchase_size(tx, quantity)
        lines.append(line)
    shown = []
    for line in lines[:5]:
        # Leave room for the company name, filing timestamp and omission count.
        if utf16_length(telegram_text('\n\n'.join([*shown, line]), limit=100_000)) > 3500:
            break
        shown.append(line)
    remaining = len(lines) - len(shown)
    if remaining:
        shown.append(f'ועוד {remaining} עסקאות מדווחות')
    return '\n\n'.join(shown)


def enqueue(job, evidence, transactions, now, conn):
    kind = evidence.get('kind')
    event_type = 'buyback_activity' if kind == 'financial' else 'ownership_activity'
    thread = destination(event_type, job['accepted_at'], now)
    if thread is None:
        return False
    accepted = datetime.fromisoformat(job['accepted_at'].replace('Z', '+00:00'))
    if kind == 'ownership' and job['form'] == '4':
        details = _insider_text(transactions, accepted.date())
        heading = '👤 עסקאות בעלי עניין · Form 4'
    elif kind == 'financial' and evidence.get('buyback_cash'):
        from sec_intelligence import _public_compact_usd
        fact = evidence['buyback_cash']
        heading = '🔄 Buyback · תשלומים שבוצעו'
        details = (f'רכישה עצמית של מניות רגילות · {_public_compact_usd(fact["usd_paid"])}\n'
                   f'תקופת הדיווח {fact["start"]} עד {fact["end"]} · {job["form"]}')
    else:
        return False
    if not details:
        return False
    tickers = json.loads(job['tickers_json'])
    universe = conn.execute('SELECT members_json FROM si_universe_snapshots WHERE id=?',
                            (job['universe_snapshot_id'],)).fetchone()
    members = json.loads(universe['members_json']) if universe else {}
    if not tickers or any((members.get(ticker) or {}).get('issuer_cik') != job['issuer_cik'] for ticker in tickers):
        return False
    company = _label(members[tickers[0]].get('company'))
    stamp = accepted.astimezone(ZoneInfo('Asia/Jerusalem')).strftime('%d/%m/%Y %H:%M')
    message = f'{heading}\n{company} · {", ".join(tickers[:3])}\n\n{details}\nדווח ל־SEC ב־{stamp} (שעון ישראל)'
    from news_notice_importance import SEC_IMPORTANCE, add_importance
    if event_type != 'ownership_activity':
        message = add_importance(message, SEC_IMPORTANCE[event_type])
    payload = json.dumps({'version': 1, 'thread': thread, 'accepted_at': job['accepted_at'], 'text': message})
    if event_type == 'buyback_activity':
        # A later filing can repeat the same reported period and amount.
        key = (f'sec-activity:v1:{event_type}:{job["issuer_cik"]}:'
               f'{fact["start"]}:{fact["end"]}:{_display_number(Decimal(fact["usd_paid"]))}')
    else:
        key = f'sec-activity:v1:{event_type}:{job["accession"]}'
    # A versioned queue state keeps older binaries from claiming this envelope.
    created = now.isoformat().replace('+00:00', 'Z')
    return bool(conn.execute("""INSERT INTO scanner_telegram_outbox
        (dedupe_key,event_type,message,status,attempts,next_attempt_at,created_at)
        VALUES(?,?,?,'sec_topic_pending',0,?,?) ON CONFLICT(dedupe_key) DO NOTHING""",
        (key, event_type, payload, created, created)).rowcount)


def deliver(row, cfg, now, send):
    try:
        payload = json.loads(row['message'])
        # Older version-1 envelopes identify Schedule 13D/G notices by the heading.
        if (row['event_type'] == 'ownership_activity' and isinstance(payload.get('text'), str)
                and payload['text'].startswith('🏦 החזקה מדווחת · ')):
            return 'sec_activity_suppressed'
        thread = destination(row['event_type'], payload['accepted_at'], now)
        if (type(payload.get('version')) is int and payload['version'] == 1 and thread and thread == payload['thread']
                and isinstance(payload['text'], str) and payload['text']
                and cfg.get('telegram_enabled')):
            return send(payload['text'], cfg, row['event_type'])
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return 'sec_activity_unavailable'
