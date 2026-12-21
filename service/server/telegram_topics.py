"""Server-only routing for Telegram forum topics."""

from __future__ import annotations

import os
import re
from urllib.parse import urlsplit


MARKET_NEWS_EVENT_TYPES = {"market_news"}
MACRO_NEWS_EVENT_TYPES = {"macro_news"}
SEC_INTELLIGENCE_EVENT_TYPES = {"sec_intelligence"}
COMPANY_REPORT_EVENT_TYPES = {"company_report"}
ANALYST_EVENT_TYPES = {"analyst_update"}
SEC_ACTIVITY_THREADS = {
    "ownership_activity": "TELEGRAM_OWNERSHIP_ACTIVITY_THREAD_ID",
    "buyback_activity": "TELEGRAM_BUYBACK_ACTIVITY_THREAD_ID",
}
SEC_ACTIVITY_EVENT_TYPES = frozenset(SEC_ACTIVITY_THREADS)
PERSONAL_NEWS_EVENT_TYPES = {"position_news", "watchlist_news", "watchlist_news_correction"}
STOCK_NEWS_EVENT_TYPES = {
    "position_news", "watchlist_news", "watchlist_news_correction", "stock_news", "correction", "news_status",
}
SIGNAL_EVENT_TYPES = {"new_signal", "signals_status"}
TRADE_EVENT_TYPES = {"entry", "entry_chart", "tp", "stop", "sell", "stop_change"}
PORTFOLIO_EVENT_TYPES = {"portfolio_status"}
NEWS_DISPLAY_EVENT_TYPES = (MARKET_NEWS_EVENT_TYPES | MACRO_NEWS_EVENT_TYPES | STOCK_NEWS_EVENT_TYPES | SEC_INTELLIGENCE_EVENT_TYPES
                            | COMPANY_REPORT_EVENT_TYPES | ANALYST_EVENT_TYPES | SEC_ACTIVITY_EVENT_TYPES)

_EDITORIAL_NOTE = re.compile(r'^\s*(?:חשיבות (?:גבוהה|בינונית|נמוכה|לא נקבעה)|מידע למעקב)\s*·')
_PUBLISHED_AT = re.compile(
    r'^\s*(?:פורסם|נקלט ב־SEC|דווח(?: בערוץ)?)\s*:\s*\d{1,4}[./-]\d{1,2}[./-]\d{1,4}\b'
    r'|^\s*פורסם:\s*זמן לא זמין\.?\s*$'
    r'|^\s*דווח ל־SEC ב־\d{1,2}/\d{1,2}/\d{4}\b'
    r'|^\s*זמן הפרסום המקורי: לא אומת\.?\s*$')
_SIGNAL_NOTE = re.compile(r'\s*ידיעה ש?אינה סיגנל\.?\s*')
_DISPLAY_CONTROLS = re.compile('[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]')


def without_news_metadata(message: str) -> str:
    """Hide generated metadata on delivery while retaining factual dates and text."""
    lines = []
    for index, line in enumerate(message.splitlines()):
        plain = _DISPLAY_CONTROLS.sub('', line)
        if _EDITORIAL_NOTE.match(plain) or _PUBLISHED_AT.match(plain) or _SIGNAL_NOTE.fullmatch(plain):
            continue
        if index == 0 and plain.startswith('סימול: '):
            cleaned = re.sub(r' · ידיעה ש?אינה סיגנל(?= · |$)', '', plain)
            if cleaned != plain:
                line = cleaned
        lines.append(line)
    return '\n'.join(lines)


def with_news_community_link(message: str, event_type: str | None) -> str:
    """Append the server-configured join link to all news, never trade alerts."""
    if event_type == 'trump_truth_post':
        return without_news_metadata(message)
    if event_type not in NEWS_DISPLAY_EVENT_TYPES:
        return message
    link = os.getenv("TELEGRAM_COMMUNITY_URL", "").strip()
    # Presentation only: stored evidence/URLs and all eligibility stay intact.
    # Apply at send-time too, so already-queued news follows the same preference.
    source_metadata = re.compile(r'^\s*(?:מקור|Source|מפרסם מקורי|קישור ישיר|קישור)\s*:', re.I)
    def public_link(match):
        url = match.group(0)
        if url == link or urlsplit(url).hostname in {'creativecommons.org', 'www.creativecommons.org'}:
            return url  # Community invitation and license notices are not news sources.
        return ''
    lines = []
    for line in without_news_metadata(message).splitlines():
        if source_metadata.match(line):
            continue
        cleaned = re.sub(r'https?://[^\s<>]+', public_link, line)
        if cleaned != line:
            cleaned = cleaned.rstrip(' :')
        lines.append(cleaned)
    from news_presentation import hide_relay_branding
    message = hide_relay_branding('\n'.join(lines))
    message = re.sub(r'\n{3,}', '\n\n', message).strip()
    parsed = urlsplit(link)
    valid = not (len(link) > 512 or parsed.scheme != "https" or parsed.netloc != "t.me" or
            not parsed.path.strip('/') or parsed.path.startswith('/c/') or
            any(char.isspace() for char in link))
    footer = "📣 להצטרפות לקהילת AI-Trader:\n" + link
    if valid and message.endswith(footer):
        message = message[:-len(footer)].rstrip()
    tails = [footer] if valid else []
    if not tails:
        return message
    suffix = '\n\n' + '\n\n'.join(tails)
    # Budget AFTER bidi isolates, not before: mixed Hebrew/Latin expands on
    # the actual wire. Preserve the CTA even for a long invite URL.
    from telegram_presentation import telegram_text, utf16_length
    if utf16_length(telegram_text(message + suffix, limit=100_000)) > 4096:
        budget = 4096 - utf16_length(telegram_text(suffix, limit=100_000))
        message = telegram_text(message, limit=budget).rstrip()
    return message + suffix


def stock_impact_enabled() -> bool:
    return os.getenv("TELEGRAM_STOCK_IMPACT_LABELS_ENABLED", "").strip().lower() == "true"


_STOCK_IMPACT_LABELS = {
    "report_up": "🟢 שיפור במדדי הפעילות המוצגים מול התקופה המקבילה",
    "report_down": "🔴 ירידה במדדי הפעילות המוצגים מול התקופה המקבילה",
    "report_mixed": "⚪ מגמה מעורבת במדדי הפעילות המוצגים",
    "target_up": "🟢 העלאת מחיר יעד",
    "target_down": "🔴 הורדת מחיר יעד",
    "target_flat": "⚪ מחיר יעד ללא שינוי",
    "rating_up": "🟢 העלאת דירוג",
    "rating_down": "🔴 הורדת דירוג",
    "both_up": "🟢 העלאת דירוג ומחיר יעד",
    "both_down": "🔴 הורדת דירוג ומחיר יעד",
    "analyst_mixed": "⚪ הדירוג ומחיר היעד השתנו בכיוונים מנוגדים",
    "initial_up": "🟢 תחילת סיקור בהמלצה חיובית",
    "initial_down": "🔴 תחילת סיקור בהמלצה שלילית",
    "initial_flat": "⚪ תחילת סיקור בהמלצה ניטרלית",
    "positive": "🟢 השפעה חיובית",
    "negative": "🔴 השפעה שלילית",
    "mixed": "⚪ השפעה מעורבת",
    "neutral": "⚪ השפעה ניטרלית",
    "unclear": "⚪ השפעה לא ברורה",
}


def with_stock_impact(message: str, impact: str | None, *, subject: str | None = None) -> str:
    if not stock_impact_enabled():
        return message
    lines = message.splitlines()
    if not lines:
        return message
    for index, line in enumerate(lines):
        label = _DISPLAY_CONTROLS.sub("", line)
        if label in _STOCK_IMPACT_LABELS.values() or (
                ' · ' in label and label.split(' · ', 1)[0] in _STOCK_IMPACT_LABELS.values()):
            break
    else:
        label = _STOCK_IMPACT_LABELS.get(impact if isinstance(impact, str) else None,
                                         _STOCK_IMPACT_LABELS["unclear"])
        index = 1
        if (subject and impact and impact.startswith(('target_', 'rating_', 'initial_'))
                and re.fullmatch(r'[A-Za-z0-9 .-]{1,90}', subject)):
            label += ' · ' + subject
        lines.insert(index, label)

    if label in (_STOCK_IMPACT_LABELS["positive"], _STOCK_IMPACT_LABELS["negative"],
                 _STOCK_IMPACT_LABELS["unclear"]):
        body = index + 1
        while body < len(lines) and not _DISPLAY_CONTROLS.sub("", lines[body]).strip():
            body += 1
        lines[index + 1:body] = [""] if body < len(lines) else []
    return "\n".join(lines)


def thread_id_for_event(event_type: str | None, *, stock_direction: str | None = None) -> int | None:
    if event_type == 'community_discussion':
        return None  # General: omit message_thread_id, never trading fallback.
    if not event_type:
        return None
    from news_direction_routing import enabled
    if stock_impact_enabled() and event_type == 'sec_intelligence':
        return None  # Dedicated SEC research is retired from Telegram.
    if stock_impact_enabled() and event_type == 'stock_news':
        names = ("TELEGRAM_MARKET_NEWS_THREAD_ID",)
    elif event_type == 'stock_news' and enabled():
        names = (("TELEGRAM_POSITIVE_STOCK_NEWS_THREAD_ID",) if stock_direction == 'positive' else
                 ("TELEGRAM_NEGATIVE_STOCK_NEWS_THREAD_ID",) if stock_direction == 'negative' else
                 ("TELEGRAM_MARKET_NEWS_THREAD_ID", "TELEGRAM_NEWS_THREAD_ID"))
    elif event_type in MARKET_NEWS_EVENT_TYPES or event_type == 'trump_truth_post':
        names = ("TELEGRAM_MARKET_NEWS_THREAD_ID", "TELEGRAM_NEWS_THREAD_ID")
    elif event_type in MACRO_NEWS_EVENT_TYPES:
        names = ("TELEGRAM_MACRO_NEWS_THREAD_ID",)
    elif event_type in ANALYST_EVENT_TYPES:
        names = ("TELEGRAM_ANALYST_UPDATES_THREAD_ID",)
    elif event_type in SEC_ACTIVITY_THREADS:
        names = (SEC_ACTIVITY_THREADS[event_type],)
    elif event_type in COMPANY_REPORT_EVENT_TYPES:
        # A missing report topic must never spill financial results into SEC/General.
        names = ("TELEGRAM_COMPANY_REPORTS_THREAD_ID",)
    elif event_type in SEC_INTELLIGENCE_EVENT_TYPES:
        # Never fall back to General or another public topic for SEC research.
        names = ("TELEGRAM_SEC_INTELLIGENCE_THREAD_ID",)
    elif event_type in PERSONAL_NEWS_EVENT_TYPES:
        names = ("TELEGRAM_PERSONAL_NEWS_THREAD_ID", "TELEGRAM_STOCK_NEWS_THREAD_ID", "TELEGRAM_NEWS_THREAD_ID")
    elif event_type in STOCK_NEWS_EVENT_TYPES:
        names = ("TELEGRAM_STOCK_NEWS_THREAD_ID", "TELEGRAM_NEWS_THREAD_ID")
    elif event_type in SIGNAL_EVENT_TYPES:
        names = ("TELEGRAM_SIGNALS_THREAD_ID", "TELEGRAM_TRADING_THREAD_ID")
    elif event_type in TRADE_EVENT_TYPES:
        names = ("TELEGRAM_AGENT_ACTIONS_THREAD_ID", "TELEGRAM_SIGNALS_THREAD_ID", "TELEGRAM_TRADES_THREAD_ID", "TELEGRAM_TRADING_THREAD_ID")
    elif event_type in PORTFOLIO_EVENT_TYPES:
        names = ("TELEGRAM_PORTFOLIO_THREAD_ID",)
    else:
        names = ("TELEGRAM_TRADING_THREAD_ID",)
    for name in names:
        value = os.getenv(name, "").strip()
        try:
            thread_id = int(value)
            if thread_id > (1 if event_type in SEC_ACTIVITY_EVENT_TYPES | MACRO_NEWS_EVENT_TYPES else 0):
                return thread_id
        except (TypeError, ValueError):
            continue
    return None


def destination_fields(chat_id: str, event_type: str | None, *, stock_direction: str | None = None) -> dict[str, str | int]:
    fields: dict[str, str | int] = {"chat_id": chat_id}
    thread_id = thread_id_for_event(event_type, stock_direction=stock_direction)
    if thread_id is not None:
        fields["message_thread_id"] = thread_id
    return fields
