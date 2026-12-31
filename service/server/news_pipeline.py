"""Persistent multi-source news feed for the paper-only stock scanner.

Provider collection and Ollama analysis are intentionally separate.  A slow news
source or model therefore cannot delay the independent price/TP/SL monitor.
Only source metadata supplied by the providers is stored as fact; model output is
stored in separate interpretation fields and never mutates a trade.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests
from telegram_news_reader import fetch_telegram_news

from database import begin_write_transaction, get_db_connection, using_postgres


UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[2]
SEC_MAP_CACHE = ROOT / ".runtime" / "sec-ticker-map.json"
DEFAULT_INTERVAL = 300
TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"}
OFFICIAL_USER_AGENT = "AI-Trader/1.0 AviramDahan/AI-Trader"
SEC_REQUEST_LOCK = threading.Lock()
NEWS_ANALYSIS_LOCK = threading.Lock()
_PUBLIC_QUEUE_SCAN_LIMIT = 96
_public_queue_after_job = 0  # Only advanced under NEWS_ANALYSIS_LOCK.
NEWS_WRITE_BATCH_SIZE = 8
SEC_LAST_REQUEST_AT = 0.0

# Yahoo's ``relatedTickers`` is useful for discovery but is not authoritative
# enough to turn common English words into a company identity.  These aliases
# are deliberately small and reviewed.  The normalised full legal name is also
# considered below, after legal suffixes have been removed.
VERIFIED_COMPANY_ALIASES: dict[str, tuple[str, ...]] = {
    "A": ("agilent", "agilent technologies"),
    "IT": ("gartner", "gartner inc"),
    "ON": ("on semiconductor", "onsemi"),
    "UAL": ("united airlines", "united airlines holdings"),
}
AMBIGUOUS_TICKER_WORDS = {"A", "AI", "ALL", "ARE", "CAN", "FOR", "IT", "ON", "OR", "SO", "TO"}
ALPHABET_SHARE_CLASSES = ("GOOG", "GOOGL")
# Alphabet's SEC filing lists these depositary shares under the same issuer.
ALPHABET_PREFERRED_TICKERS = ("GOOGM", "GOOGN")
WATCHLIST_COMPANY_ALIASES = {"GOOG": ("google",), "GOOGL": ("google",), "MU": ("micron",)}


def watchlist_issuer_tickers(ticker: str, *, title: str = "") -> tuple[str, ...]:
    """Use a reviewed issuer relationship only for news subscriptions."""
    if ticker in ALPHABET_SHARE_CLASSES:
        return ALPHABET_SHARE_CLASSES
    if ticker in ALPHABET_PREFERRED_TICKERS and title and _notification_subject(
            {"title": title}, "GOOGL", "Alphabet Inc.", watchlist=True):
        return (*ALPHABET_SHARE_CLASSES, ticker)
    return (ticker,)


class ProviderRateLimited(RuntimeError):
    def __init__(self, message: str, retry_after: int = 900):
        super().__init__(message)
        self.retry_after = retry_after


def _now(at: datetime | None = None) -> datetime:
    value = at or datetime.now(UTC)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _z(at: datetime | None = None) -> str:
    return _now(at).isoformat().replace("+00:00", "Z")


def _publication_time_he(value: str) -> str:
    try:
        stamp = datetime.fromisoformat(_normal_iso(str(value)))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        return stamp.astimezone(ZoneInfo("Asia/Jerusalem")).strftime("%d/%m/%Y %H:%M") + " (שעון ישראל)"
    except (TypeError, ValueError):
        return "זמן לא זמין"


def _normal_iso(value: str) -> str:
    # Python 3.10 rejects e.g. BLS Atom ".21-04:00"; pad to six digits.
    return re.sub(r"\.(\d{1,5})(?=Z|[+-]\d{2}:\d{2}$)",
                  lambda match: "." + match.group(1).ljust(6, "0"), value.replace("Z", "+00:00"))


def _parse_time(value: Any, fallback: datetime | None = None) -> datetime:
    if isinstance(value, datetime):
        return _now(value)
    text = str(value or "").strip()
    if text:
        try:
            return _now(datetime.fromisoformat(_normal_iso(text)))
        except ValueError:
            try:
                return _now(parsedate_to_datetime(text))
            except (TypeError, ValueError, OverflowError):
                pass
    return _now(fallback)


def _published_time(value: Any) -> datetime | None:
    """Source timestamps must be explicit; never substitute collection time."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return _now(datetime.fromisoformat(_normal_iso(text)))
    except ValueError:
        try:
            return _now(parsedate_to_datetime(text))
        except (TypeError, ValueError, OverflowError):
            return None


def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(os.getenv(name, default))))
    except (TypeError, ValueError):
        return default


def _float_env(name: str, default: float, low: float, high: float) -> float:
    try:
        return min(high, max(low, float(os.getenv(name, default))))
    except (TypeError, ValueError):
        return default


def feed_settings() -> dict[str, Any]:
    cadence = _int_env("STOCK_SCANNER_NEWS_FEED_INTERVAL_SECONDS", DEFAULT_INTERVAL, 300, 21600)
    return {
        "enabled": os.getenv("STOCK_SCANNER_NEWS_FEED_ENABLED", "true").lower() == "true",
        "cadence": cadence,
        "yahoo_cadence": _int_env("STOCK_SCANNER_YAHOO_NEWS_INTERVAL_SECONDS", 900, 300, 21600),
        "yahoo_tickers": _int_env("STOCK_SCANNER_YAHOO_NEWS_TICKERS_PER_CYCLE", 20, 1, 50),
        "scan_bridge_max_age": _int_env("STOCK_SCANNER_NEWS_SCAN_BRIDGE_MAX_AGE_HOURS", 6, 1, 24),
        "analysis_interval": _int_env("STOCK_SCANNER_NEWS_AI_INTERVAL_SECONDS", 2, 1, 3600),
        # Large JSON batches can exhaust Ollama's output budget mid-object.
        "analysis_batch": _int_env("STOCK_SCANNER_NEWS_AI_BATCH_SIZE", 3, 1, 30),
        "alert_min_relevance": _float_env("STOCK_SCANNER_NEWS_ALERT_MIN_RELEVANCE", .55, 0, 1),
        "broad_alert_min_relevance": _float_env("STOCK_SCANNER_TELEGRAM_BROAD_NEWS_MIN_RELEVANCE", .70, .70, 1),
        "sec_user_agent": os.getenv("NEWS_SEC_USER_AGENT", "").strip(),
    }


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _loads(value: Any, default: Any) -> Any:
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _strip_markup(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(str(value or "")))
    return re.sub(r"\s+", " ", text).strip()


def _canonical_url(value: str) -> str:
    parts = urlsplit(str(value or "").strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in TRACKING_PARAMS]
    return urlunsplit(("https", parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), ""))


def _normal_title(value: str) -> str:
    if '%' in value and 'eurozone' in value.lower() and ('-' in value or '−' in value):
        from news_eurozone_cpi import signed_identity

        value = signed_identity(value)
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _headline_verifies_ticker(ticker: str, company: str, title: str, *, watchlist=False) -> bool:
    """Verify a headline using an exact ticker or a controlled company alias.

    A short/common ticker is never accepted merely because its letters appear
    as an ordinary word.  Company matching uses a reviewed alias or the full
    company identity, never just the first word of a legal name.
    """
    from news_issuer_tokens import ampersand_identity, compound_brand, explicit_symbol, without_venue

    title = without_venue(title)
    title_normalized = _normal_title(title)
    words = set(title_normalized.split())
    symbol = ticker.upper().replace(".", "-")
    tickers = watchlist_issuer_tickers(symbol) if watchlist else (symbol,)
    if any(t not in AMBIGUOUS_TICKER_WORDS and explicit_symbol(t, title) for t in tickers):
        return True
    if compound_brand(company or "", title):
        return True
    suffixes = {"inc", "incorporated", "corp", "corporation", "company", "co", "common", "stock", "class",
                "holdings", "holding", "group", "plc", "ltd", "limited"}
    legal_name = _normal_title(company)
    identity_words = [word for word in legal_name.split() if word not in suffixes]
    reviewed = set(VERIFIED_COMPANY_ALIASES.get(symbol, ()))
    if watchlist:
        reviewed.update(WATCHLIST_COMPANY_ALIASES.get(symbol, ()))
    aliases = set(reviewed)
    if legal_name:
        aliases.add(legal_name)
    if identity_words:
        aliases.add(" ".join(identity_words))
    # Single-word aliases are allowed only when explicitly reviewed or when the
    # legal identity itself has one distinctive word (e.g. Gartner, Microsoft).
    for alias in sorted(aliases, key=len, reverse=True):
        normalized = _normal_title(alias)
        if not normalized:
            continue
        if "&" in (company or "") and alias not in reviewed:
            if " " in normalized and ampersand_identity(company, normalized, title):
                return True
            continue
        if " " in normalized and f" {normalized} " in f" {title_normalized} ":
            return True
        if normalized in reviewed and normalized in words:
            return True
        if len(identity_words) == 1 and normalized == identity_words[0] and len(normalized) >= 5 and normalized in words:
            return True
    return False


def _notification_subject(row, ticker, company, *, watchlist=False, allow_question=False):
    """Require headline evidence for a displayed ticker on strict news routes."""
    from news_public_importance import source_importance

    title = row.get("title") or ""
    from news_event_timing import supplier_bankruptcy_subject

    debtor = supplier_bankruptcy_subject(title)
    if debtor is not None:
        return bool(debtor and _headline_verifies_ticker(ticker, company, debtor, watchlist=watchlist))
    _, reason = source_importance(title)
    if reason == "public_quality_opinion_or_promotion" and not allow_question:
        return False
    # An example or comparison following the actual event is not the subject.
    if allow_question:
        from news_event_selection import subject_text
        title = subject_text(title)
    main = re.split(r';\s+|\b(?:unlike|versus|compared (?:with|to)|in contrast to|when)\b',
                    title, maxsplit=1, flags=re.I)[0]
    return _headline_verifies_ticker(ticker, company, main, watchlist=watchlist)


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _source_key(item: dict[str, Any]) -> str:
    return _sha("|".join((item["provider"], _canonical_url(item["url"]))))


def _article_title(value: str) -> str:
    # Do not add currency tokens to company/ticker matching.
    if '£' in value or '€' in value:
        from news_takeover_rejection import currency_identity

        value = currency_identity(value)
    return _normal_title(value)


def _canonical_key(item: dict[str, Any]) -> str:
    explicit_accession = str(item.get("accession_number") or "").strip()
    if re.fullmatch(r"\d{10}-\d{2}-\d{6}", explicit_accession):
        return "sec:" + explicit_accession
    url = _canonical_url(item["url"])
    accession = re.search(r"\b\d{10}-\d{2}-\d{6}\b", url)
    if accession:
        return "sec:" + accession.group(0)
    tickers = ",".join(sorted(item.get("tickers") or []))
    day = _parse_time(item.get("published_at")).date().isoformat()
    # Exact normalized headline + verified tickers + day is conservative: it
    # merges exact syndication while avoiding similarity-based false joins.
    # Relay suffixes identify a provider, not a new reported fact.
    title = re.sub(r'\s*\|FJ\s*$', '', item['title'], flags=re.I)
    return "event:" + _sha(f"{_article_title(title)}|{tickers}|{day}")


def _version_excerpt(provider, excerpt):
    from news_copy import without_relay_credits

    text = str(excerpt or "")
    if provider == "telegram_channels":
        text = without_relay_credits(text)
    return _article_title(text)


def _event_version(item: dict[str, Any]) -> str:
    # Provider feeds routinely correct publication timestamps without changing
    # the story.  A timestamp-only change must not create another Telegram
    # alert for the same article.
    return _sha("|".join((_article_title(item["title"]),
                          _version_excerpt(item.get("provider"), item.get("source_excerpt")))))[:20]


def _request(url: str, state: dict[str, Any], user_agent: str) -> tuple[bytes | None, dict[str, Any]]:
    headers = {"User-Agent": user_agent, "Accept": "application/rss+xml, application/atom+xml, application/json, application/xml;q=0.9, */*;q=0.1"}
    if state.get("etag"):
        headers["If-None-Match"] = state["etag"]
    if state.get("last_modified"):
        headers["If-Modified-Since"] = state["last_modified"]
    session = requests.Session()
    session.trust_env = False
    response = session.get(url, headers=headers, timeout=25)
    if response.status_code == 304:
        return None, {"etag": state.get("etag") or "", "last_modified": state.get("last_modified") or "",
                      "not_modified": True}
    if response.status_code == 429:
        try:
            retry = int(response.headers.get("Retry-After", "900"))
        except ValueError:
            retry_at = _published_time(response.headers.get("Retry-After"))
            retry = max(1, int((retry_at - _now()).total_seconds())) if retry_at else 900
        raise ProviderRateLimited("HTTP 429", retry)
    response.raise_for_status()
    return response.content, {"etag": response.headers.get("ETag", ""),
                              "last_modified": response.headers.get("Last-Modified", ""),
                              "not_modified": False}


def _sec_request(url: str, state: dict[str, Any], user_agent: str) -> tuple[bytes | None, dict[str, Any]]:
    """Bounded official-only transport shared with structured SEC ingestion."""
    from sec_transport import fetch
    from retry_policy import DeferredProviderError
    try:
        body, meta = fetch(url, user_agent, max_bytes=4_000_000,
                           etag=state.get("etag") or "", modified=state.get("last_modified") or "")
    except DeferredProviderError as exc:
        raise ProviderRateLimited("SEC temporarily unavailable", exc.retry_after_seconds) from exc
    return body, {"etag": meta.get("etag", ""), "last_modified": meta.get("modified", ""),
                  "not_modified": body is None}


def _rss_items(content: bytes, provider: str, publisher: str, scope: str,
               source_kind: str = "headline_summary", news_category: str = "macro") -> list[dict[str, Any]]:
    root = ET.fromstring(content)
    nodes = list(root.findall(".//item")) or list(root.findall(".//{http://www.w3.org/2005/Atom}entry"))
    output: list[dict[str, Any]] = []
    for node in nodes:
        def text_of(*names: str) -> str:
            for name in names:
                found = node.find(name)
                if found is not None and found.text:
                    return found.text.strip()
            return ""
        title = _strip_markup(text_of("title", "{http://www.w3.org/2005/Atom}title"))
        link = text_of("link")
        if not link:
            atom_link = node.find("{http://www.w3.org/2005/Atom}link")
            link = atom_link.attrib.get("href", "") if atom_link is not None else ""
        url = _canonical_url(link)
        published_raw = text_of("pubDate", "{http://www.w3.org/2005/Atom}published",
                                "{http://purl.org/dc/elements/1.1/}date",
                                "{http://www.w3.org/2005/Atom}updated")
        published = _published_time(published_raw)
        excerpt = _strip_markup(text_of("description", "{http://www.w3.org/2005/Atom}summary",
                                        "{http://www.w3.org/2005/Atom}content"))
        if title and url and published:
            output.append({"provider": provider, "publisher": publisher, "title": title[:500], "url": url,
                           "published_at": _z(published), "source_excerpt": excerpt[:1500],
                           "tickers": [], "scope": scope, "source_kind": source_kind,
                           # Feed excerpts are not the full article body.
                           "headline_only": True, "news_category": news_category})
    return output


def _fetch_federal_reserve(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    content, meta = _request("https://www.federalreserve.gov/feeds/press_all.xml", state,
                             "AI-Trader paper scanner (https://github.com/AviramDahan/AI-Trader)")
    items = [] if content is None else _rss_items(content, "federal_reserve", "Federal Reserve Board", "market")
    return {"items": items, **meta, "status": "not_modified" if content is None else "ok",
            "coverage": "All Federal Reserve Board press releases; shared official RSS metadata, not full articles"}


def _fetch_bea(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    from news_official_macro import bulletin, pce_evidence, release_kind
    from operation_mode import news_only

    if not news_only():
        return {"items": [], "status": "disabled", "coverage": "Official news-only macro releases"}
    user_agent = OFFICIAL_USER_AGENT
    content, meta = _request("https://apps.bea.gov/rss/rss.xml", state, user_agent)
    output, errors = [], []
    oldest = at - timedelta(hours=_int_env("STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS", 6, 1, 24))
    if content is not None:
        for item in _rss_items(content, "bea", "U.S. Bureau of Economic Analysis", "market"):
            if not oldest <= _parse_time(item["published_at"]) <= at:
                continue
            kind = release_kind(item["url"])
            if kind == "pce":
                try:
                    # One fixed-host release request, with no fetch of arbitrary
                    # links discovered inside the page.
                    with requests.Session() as session:
                        session.trust_env = False
                        with session.get(item["url"], headers={"User-Agent": user_agent},
                                         allow_redirects=False, stream=True, timeout=(5, 10)) as response:
                            if response.status_code != 200:
                                raise ValueError("bea_release_http_status")
                            data = bytearray()
                            for chunk in response.iter_content(16384):
                                data.extend(chunk)
                                if len(data) > 512 * 1024:
                                    raise ValueError("bea_release_too_large")
                    item["source_excerpt"] = pce_evidence(item["url"], _strip_markup(data.decode("utf-8")))
                    if not item["source_excerpt"]:
                        raise ValueError("bea_pce_evidence_missing")
                except (ValueError, OSError, requests.RequestException) as exc:
                    errors.append("bea_release:" + type(exc).__name__)
                    continue
            if kind and bulletin(item, item["source_excerpt"]):
                output.append(item)
    if errors:
        # Retry the original RSS entry if its independently loaded evidence was
        # unavailable. Already delivered release URLs retain their existing keys.
        meta = {**meta, "etag": "", "last_modified": ""}
    return {"items": output, **meta, "errors": errors,
            "status": "degraded" if errors else "not_modified" if content is None else "ok",
            "coverage": "Official BEA GDP and PCE price-index releases"}


def _fetch_bls(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    user_agent = feed_settings()["sec_user_agent"] or "AI-Trader paper scanner (https://github.com/AviramDahan/AI-Trader)"
    feeds = (
        ("https://www.bls.gov/feed/empsit.rss", "BLS Employment Situation"),
        ("https://www.bls.gov/feed/cpi.rss", "BLS Consumer Price Index"),
        ("https://www.bls.gov/feed/jolts.rss", "BLS Job Openings and Labor Turnover"),
    )
    return _fetch_rss_collection(state, "bls", feeds, user_agent, at,
                                 "Official BLS Employment, CPI and JOLTS release RSS metadata", "macro")


def _fetch_ecb(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    from news_ecb_release import release_evidence, release_kind, release_url
    from operation_mode import news_only

    feeds = (
        ("https://www.ecb.europa.eu/rss/press.html", "European Central Bank"),
        ("https://www.ecb.europa.eu/rss/statpress.html", "European Central Bank — Statistics"),
    )
    result = _fetch_rss_collection(state, "ecb", feeds, OFFICIAL_USER_AGENT, at,
        "ECB official monetary-policy and statistical releases; latest RSS window, not a live wire", "macro")
    if not news_only():
        return result
    from news_official_macro import bulletin

    output = []
    oldest = at - timedelta(hours=_int_env("STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS", 6, 1, 24))
    for item in result['items']:
        kind = release_kind(item['title'])
        if not kind:
            output.append(item)
            continue
        if not oldest <= _parse_time(item['published_at']) <= at:
            continue
        try:
            url = release_url(item['url'], kind)
            with requests.Session() as session:
                session.trust_env = False
                with session.get(url, headers={'User-Agent': OFFICIAL_USER_AGENT}, allow_redirects=False,
                                 stream=True, timeout=(5, 10)) as response:
                    if response.status_code != 200 or not response.headers.get('Content-Type', '').startswith('text/html'):
                        raise ValueError('ecb_release_unavailable')
                    body = bytearray()
                    for chunk in response.iter_content(16384):
                        body.extend(chunk)
                        if len(body) > 512 * 1024:
                            raise ValueError('ecb_release_too_large')
            excerpt = release_evidence(item['title'], kind, body.decode('utf-8'))
            if not bulletin(item, excerpt):
                raise ValueError('ecb_release_facts_not_verified')
        except (ValueError, OSError, requests.RequestException):
            result['status'] = 'degraded'
            result['errors'].append(f'ecb_release:{kind}:evidence_unavailable')
            feed = feeds[1 if kind == 'rates' else 0][0]
            result['checkpoint']['feeds'][feed].update(etag='', last_modified='')
            continue
        output.append({**item, 'source_excerpt': excerpt, 'headline_only': False})
    return {**result, 'items': output}


def _fetch_global_voices(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    content, meta = _request("https://globalvoices.org/feed/", state, OFFICIAL_USER_AGENT)
    items = []
    if content is not None:
        items = _rss_items(content, "global_voices", "Global Voices", "market", news_category="world")
        authors = {_canonical_url(node.findtext("link", "")):
                   _strip_markup(node.findtext("{http://purl.org/dc/elements/1.1/}creator", ""))
                   for node in ET.fromstring(content).findall('.//item')}
        # Attribution is required by this publisher's CC BY republication policy.
        items = [item for item in items if authors.get(item['url'])]
        for item in items:
            item['publisher'] = 'Global Voices — ' + authors[item['url']]
            item['source_excerpt'] = ''  # Translate only the headline, no article/media copying.
    return {"items": items, **meta, "status": "not_modified" if content is None else "ok",
            "coverage": "Global Voices latest 15 world-news RSS headlines; author attributed, CC BY 3.0"}


def _fetch_rss_collection(state: dict[str, Any], provider: str, feeds: tuple[tuple[str, str], ...],
                          user_agent: str, at: datetime, coverage: str, news_category: str) -> dict[str, Any]:
    """Fetch independent RSS endpoints without letting one failure discard the rest."""
    checkpoint = _loads(state.get("checkpoint_json"), {})
    feed_states = checkpoint.setdefault("feeds", {})
    output: list[dict[str, Any]] = []
    errors: list[str] = []
    not_modified = 0
    successes = 0
    retry_seconds = 0
    for url, label in feeds:
        feed_state = dict(feed_states.get(url) or {})
        try:
            content, meta = _request(url, feed_state, user_agent)
            feed_states[url] = {"etag": meta.get("etag") or "",
                                "last_modified": meta.get("last_modified") or "",
                                "last_success_at": _z(at), "error": None}
            successes += 1
            if content is None:
                not_modified += 1
            else:
                output.extend(_rss_items(content, provider, label, "market",
                                         news_category=news_category))
        except ProviderRateLimited as exc:
            feed_states[url] = {**feed_state, "error": "rate_limited",
                                "retry_after": exc.retry_after, "last_attempt_at": _z(at)}
            retry_seconds = max(retry_seconds, exc.retry_after)
            errors.append(f"{url}:rate_limited")
        except Exception as exc:
            feed_states[url] = {**feed_state, "error": type(exc).__name__, "last_attempt_at": _z(at)}
            from retry_policy import detail
            errors.append(f"{label}:{detail(exc)}")
    if not successes and errors:
        if retry_seconds:
            raise ProviderRateLimited("all provider endpoints rate limited", retry_seconds)
        raise RuntimeError(";".join(errors[:5]))
    return {"items": output, "checkpoint": checkpoint, "coverage": coverage,
            "errors": errors, "not_modified_count": not_modified,
            "retry_seconds": retry_seconds or None,
            "status": "degraded" if errors else ("not_modified" if not_modified == len(feeds) else "ok")}


def _fetch_fda(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    feeds = (("https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml",
              "U.S. Food and Drug Administration (FDA)"),)
    return _fetch_rss_collection(state, "fda", feeds,
                                 "AI-Trader paper scanner (https://github.com/AviramDahan/AI-Trader)",
                                 at,
                                 "Official FDA press-release RSS metadata; no forced ticker assignment", "industry")


def _fetch_ftc(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    # Use the already configured operator identity, as BLS does. FTC rejects
    # the generic agent despite publishing these unchanged official feeds.
    user_agent = feed_settings()["sec_user_agent"] or OFFICIAL_USER_AGENT
    feeds = (
        ("https://www.ftc.gov/feeds/press-release.xml", "U.S. Federal Trade Commission (FTC)"),
        ("https://www.ftc.gov/feeds/press-release-consumer-protection.xml", "FTC Consumer Protection"),
        ("https://www.ftc.gov/feeds/press-release-competition.xml", "FTC Competition"),
    )
    return _fetch_rss_collection(state, "ftc", feeds,
                                 user_agent,
                                 at,
                                 "Official FTC press-release RSS metadata; no forced ticker assignment", "industry")


def _fetch_eia(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    feeds = (
        ("https://www.eia.gov/rss/todayinenergy.xml", "U.S. Energy Information Administration — Today in Energy"),
        ("https://www.eia.gov/rss/press_rss.xml", "U.S. Energy Information Administration — Press Releases"),
    )
    return _fetch_rss_collection(state, "eia", feeds,
                                 "AI-Trader paper scanner (https://github.com/AviramDahan/AI-Trader)",
                                 at,
                                 "Official EIA energy analysis and press-release RSS metadata", "industry")


def _fetch_doj(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    url = ("https://www.justice.gov/api/v1/press_releases.json?sort=created&direction=DESC&pagesize=50"
           "&fields=uuid,title,url,date,teaser")
    content, meta = _request(url, state,
                             "AI-Trader paper scanner (https://github.com/AviramDahan/AI-Trader)")
    if content is None:
        return {"items": [], **meta, "status": "not_modified",
                "coverage": "Latest 50 official DOJ press releases per request; no forced ticker assignment"}
    payload = json.loads(content)
    output: list[dict[str, Any]] = []
    for raw in payload.get("results") or []:
        published = None
        try:
            published = datetime.fromtimestamp(float(raw.get("date")), UTC)
        except (TypeError, ValueError, OSError):
            published = _published_time(raw.get("date"))
        title = _strip_markup(raw.get("title", ""))
        url_value = _canonical_url(raw.get("url", ""))
        if title and url_value and published:
            output.append({"provider": "doj", "publisher": "U.S. Department of Justice",
                           "title": title[:500], "url": url_value, "published_at": _z(published),
                           "source_excerpt": _strip_markup(raw.get("teaser", ""))[:1500],
                           "tickers": [], "scope": "market", "source_kind": "official_api_summary",
                           "headline_only": not bool(raw.get("teaser")), "news_category": "industry"})
    return {"items": output, **meta,
            "coverage": "Latest 50 official DOJ press releases per request; no forced ticker assignment"}


def _sec_ticker_map(user_agent: str, at: datetime, *, universe=None) -> dict[str, list[str]]:
    allowed: set[str] = set(universe or ())
    if universe is None:
        try:
            from stock_scanner import load_universe
            allowed.update(load_universe())
        except Exception:
            pass
    try:
        conn = get_db_connection(); cur = conn.cursor()
        cur.execute("SELECT DISTINCT ticker FROM scanner_trades WHERE status='open' AND is_shadow=0")
        allowed.update(row["ticker"] for row in cur.fetchall())
        cur.execute("SELECT ticker FROM scanner_news_watchlist WHERE enabled=1")
        allowed.update(row["ticker"] for row in cur.fetchall()); conn.close()
    except Exception:
        pass
    try:
        cached = json.loads(SEC_MAP_CACHE.read_text(encoding="utf-8"))
        all_mapping = cached.get("all_cik_to_tickers")
        if (0 <= _now(at).timestamp() - float(cached["fetched_at"]) < 86400 and all_mapping):
            return {cik: [ticker for ticker in tickers if not allowed or ticker in allowed]
                    for cik, tickers in all_mapping.items()
                    if any(not allowed or ticker in allowed for ticker in tickers)}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    content, _ = _sec_request("https://www.sec.gov/files/company_tickers_exchange.json", {}, user_agent)
    if content is None:
        raise RuntimeError("SEC ticker map returned no body")
    payload = json.loads(content)
    fields = payload.get("fields") or []
    data = payload.get("data") or []
    cik_index, ticker_index = fields.index("cik"), fields.index("ticker")
    all_mapping: dict[str, list[str]] = {}
    for row in data:
        ticker = str(row[ticker_index]).upper().replace(".", "-")
        all_mapping.setdefault(str(row[cik_index]).zfill(10), []).append(ticker)
    SEC_MAP_CACHE.parent.mkdir(exist_ok=True)
    temporary = SEC_MAP_CACHE.with_suffix(".tmp")
    temporary.write_text(_json({"fetched_at": _now(at).timestamp(), "all_cik_to_tickers": all_mapping}), encoding="utf-8")
    temporary.replace(SEC_MAP_CACHE)
    return {cik: [ticker for ticker in tickers if not allowed or ticker in allowed]
            for cik, tickers in all_mapping.items()
            if any(not allowed or ticker in allowed for ticker in tickers)}


def _sec_priority_ciks(mapping: dict[str, list[str]], checkpoint: dict[str, Any], limit: int) -> tuple[list[str], int]:
    conn = get_db_connection(); cur = conn.cursor()
    cur.execute("SELECT DISTINCT ticker FROM scanner_trades WHERE status='open' AND is_shadow=0 ORDER BY ticker")
    open_symbols = [row["ticker"] for row in cur.fetchall()]
    cur.execute("SELECT ticker FROM scanner_news_watchlist WHERE enabled=1 ORDER BY created_at")
    watch_symbols = [row["ticker"] for row in cur.fetchall()]
    conn.close()
    reverse = {ticker: cik for cik, tickers in mapping.items() for ticker in tickers}
    priority: list[str] = []
    for ticker in open_symbols + watch_symbols:
        cik = reverse.get(ticker)
        if cik and cik not in priority:
            priority.append(cik)
    remainder = [cik for cik in sorted(mapping) if cik not in priority]
    if not priority and not remainder:
        return [], 0
    offset = int(checkpoint.get("cik_offset") or 0)
    if len(priority) >= limit:
        index = offset % len(priority)
        rotated_priority = priority[index:] + priority[:index]
        return rotated_priority[:limit], (index + limit) % len(priority)
    selected = list(priority)
    if remainder:
        index = offset % len(remainder)
        rotated = remainder[index:] + remainder[:index]
        capacity = limit - len(selected)
        selected.extend(rotated[:capacity])
        return selected, (index + max(capacity, 1)) % len(remainder)
    return selected, 0


def _sec_submission_items(payload: dict[str, Any], cik: str, tickers: list[str], at: datetime) -> list[dict[str, Any]]:
    recent = ((payload.get("filings") or {}).get("recent") or {})
    accessions = recent.get("accessionNumber") or []
    output: list[dict[str, Any]] = []
    age = timedelta(hours=_int_env("STOCK_SCANNER_NEWS_FEED_MAX_AGE_HOURS", 168, 24, 720) + 48)
    company = str(payload.get("name") or "SEC EDGAR filer").strip()
    for index, accession in enumerate(accessions[:250]):
        def field(name: str) -> str:
            values = recent.get(name) or []
            return str(values[index] or "").strip() if index < len(values) else ""
        published = _published_time(field("acceptanceDateTime")) or _published_time(field("filingDate"))
        if not published or published < at - age or published > at + timedelta(minutes=10):
            continue
        accession = str(accession or "").strip()
        document = field("primaryDocument")
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or not document:
            continue
        archive_cik = str(int(cik))
        url = f"https://www.sec.gov/Archives/edgar/data/{archive_cik}/{accession.replace('-', '')}/{document}"
        form = field("form") or "filing"
        description = _strip_markup(field("primaryDocDescription"))
        output.append({"provider": "sec_edgar", "publisher": company + " (SEC EDGAR filer)",
                       "title": f"{company} — SEC {form}"[:500], "url": url,
                       "published_at": _z(published), "source_excerpt": description[:1500],
                       "tickers": tickers, "scope": "universe", "source_kind": "filing_metadata",
                       "headline_only": not bool(description), "news_category": "company",
                       "accession_number": accession})
    return output


def _fetch_sec(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    user_agent = feed_settings()["sec_user_agent"]
    if not user_agent or "@" not in user_agent:
        raise ValueError("NEWS_SEC_USER_AGENT must identify the operator and contact email")
    mapping = _sec_ticker_map(user_agent, at)
    url = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&output=atom&count=100"
    checkpoint = _loads(state.get("checkpoint_json"), {})
    atom_error = None
    partial_errors: list[str] = []
    content, meta = None, {}
    atom_retry_at = _published_time(checkpoint.get("edgar_current_retry_at"))
    if atom_retry_at is not None and atom_retry_at > at:
        partial_errors.append("edgar_current:Timeout")
    else:
        try:
            content, meta = _sec_request(url, state, user_agent)
        except requests.exceptions.Timeout as exc:
            atom_error = exc
            partial_errors.append("edgar_current:Timeout")
            checkpoint["edgar_current_retry_at"] = _z(at + timedelta(minutes=10))
        else:
            checkpoint.pop("edgar_current_retry_at", None)
    raw = [] if content is None else _rss_items(content, "sec_edgar", "U.S. Securities and Exchange Commission (SEC)",
                                                 "universe", "filing_metadata", "company")
    output = []
    for item in raw:
        match = re.search(r"\((\d{10})\)", item["title"] + " " + item.get("source_excerpt", ""))
        tickers = mapping.get(match.group(1), []) if match else []
        if not tickers:
            continue
        item["tickers"] = tickers
        filer = re.search(r"^\s*[^-]+-\s*(.+?)\s*\(\d{10}\)", item["title"])
        if filer:
            item["publisher"] = filer.group(1).strip() + " (SEC EDGAR filer)"
        output.append(item)
    submissions = checkpoint.setdefault("submissions", {})
    request_limit = _int_env("STOCK_SCANNER_SEC_SUBMISSIONS_PER_CYCLE", 4, 1, 20)
    selected, next_offset = _sec_priority_ciks(mapping, checkpoint, request_limit)
    submission_304 = submissions_succeeded = retry_seconds = 0
    for cik in selected:
        cik_state = dict(submissions.get(cik) or {})
        try:
            body, cik_meta = _sec_request(f"https://data.sec.gov/submissions/CIK{cik}.json", cik_state, user_agent)
            submissions[cik] = {"etag": cik_meta.get("etag") or "",
                                "last_modified": cik_meta.get("last_modified") or "",
                                "last_checked_at": _z(at), "error": None,
                                "last_accession": cik_state.get("last_accession")}
            if body is None:
                submission_304 += 1
                submissions_succeeded += 1
                continue
            payload = json.loads(body)
            items = _sec_submission_items(payload, cik, mapping.get(cik, []), at)
            output.extend(items)
            recent_accessions = ((payload.get("filings") or {}).get("recent") or {}).get("accessionNumber") or []
            if recent_accessions:
                submissions[cik]["last_accession"] = recent_accessions[0]
            submissions_succeeded += 1
        except ProviderRateLimited as exc:
            if not output and not submissions_succeeded:
                raise
            retry_seconds = exc.retry_after
            partial_errors.append("edgar_submissions:rate_limited")
            break
        except Exception as exc:
            submissions[cik] = {**cik_state, "last_checked_at": _z(at), "error": type(exc).__name__}
            partial_errors.append(f"CIK{cik}:{type(exc).__name__}")
    if not retry_seconds:
        checkpoint["cik_offset"] = next_offset
    if atom_error is not None and not submissions_succeeded:
        raise atom_error
    coverage = (f"Latest 100 EDGAR feed plus {len(selected)} bounded company Submissions API checks; "
                "open positions/watchlist prioritized; verified CIK/ticker mapping")
    status = "degraded" if partial_errors else ("not_modified" if content is None and submission_304 == len(selected) else "ok")
    return {"items": output, **meta, "checkpoint": checkpoint, "coverage": coverage,
            "errors": partial_errors, "not_modified_count": submission_304 + int(meta.get("not_modified", False)),
            "retry_seconds": retry_seconds, "status": status}


def _priority_tickers(limit: int, checkpoint: dict[str, Any]) -> tuple[list[tuple[str, str]], dict[str, Any], str]:
    conn = get_db_connection(); cur = conn.cursor()
    cur.execute("SELECT DISTINCT ticker,company FROM scanner_trades WHERE status='open' AND is_shadow=0 ORDER BY ticker")
    open_rows = [(row["ticker"], row["company"]) for row in cur.fetchall()]
    cur.execute("SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1 ORDER BY created_at")
    watch_rows = [(row["ticker"], row["company"]) for row in cur.fetchall()]
    cur.execute("SELECT ticker,company FROM scanner_signals WHERE status IN ('ACTIVE','PENDING_ENTRY') AND valid_until>? GROUP BY ticker,company ORDER BY MAX(updated_at) DESC", (_z(),))
    signal_rows = [(row["ticker"], row["company"]) for row in cur.fetchall()]
    cur.execute("SELECT ticker,MAX(company) company,MAX(id) latest FROM scanner_candidates WHERE status='candidate' GROUP BY ticker ORDER BY latest DESC LIMIT 100")
    candidates = [(row["ticker"], row["company"] or row["ticker"]) for row in cur.fetchall()]
    conn.close()
    # Rotate beyond technical candidates too; no network/LLM call for discovery.
    try:
        members = _loads((ROOT / '.runtime/stock-universe.json').read_text(encoding='utf-8'), {})['members']
        candidates.extend((ticker, value.get('company') or ticker) for ticker, value in sorted(members.items()))
    except (OSError, KeyError, TypeError, AttributeError):
        pass
    fixed: list[tuple[str, str]] = []
    seen: set[str] = set()
    for row in open_rows + watch_rows + signal_rows:
        if row[0] not in seen:
            fixed.append(row); seen.add(row[0])
    remaining = max(0, limit - len(fixed))
    pool = []
    for row in candidates:
        if row[0] not in seen:
            pool.append(row); seen.add(row[0])
    offset = int(checkpoint.get("candidate_offset") or 0) % max(len(pool), 1)
    rotated = (pool[offset:] + pool[:offset])[:remaining]
    next_offset = (offset + len(rotated)) % max(len(pool), 1)
    selected = (fixed + rotated)[:max(limit, len(open_rows) + len(watch_rows))]
    coverage = f"{len(open_rows)} open-position, {len(watch_rows)} watchlist, {len(signal_rows)} active-signal; {len(rotated)}/{len(pool)} rotating outside-priority tickers; {len(selected)} selected (not full-universe coverage per cycle)"
    return selected, {"candidate_offset": next_offset}, coverage


def _fetch_yahoo_priority(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    import time
    from news_events.yahoo_metadata import fetch_news as fetch_recent_news
    from news_events import yahoo_press_release
    from news_watchlist_editorial import decision, enabled as watchlist_editorial_enabled, wire_integration_headline
    from news_public_facts import enabled as require_public_facts, source_reason
    started=time.monotonic()
    selected, checkpoint, coverage = _priority_tickers(feed_settings()["yahoo_tickers"],
                                                       _loads(state.get("checkpoint_json"), {}))
    watched = {}
    from news_publication_gate import enabled as gate_enabled
    editorial = watchlist_editorial_enabled() or gate_enabled()
    enrich_releases = require_public_facts()
    if editorial or any(ticker in WATCHLIST_COMPANY_ALIASES for ticker, _ in selected):
        with get_db_connection() as conn:
            watched = {row["ticker"]: row["company"] for row in conn.execute(
                "SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1"
            )}
    release_attempts = {}
    output: list[dict[str, Any]] = []
    errors: list[str] = []
    received = rejected_assignment = attempted = successful = 0
    from news_issuer_tokens import compound_subjects, display_names

    identities = dict(selected)
    display_names(identities)
    for ticker, company in selected:
        try:
            attempted += 1
            fetched = (fetch_recent_news(ticker, company, 168,
                        issuer_tickers=(*ALPHABET_SHARE_CLASSES, *ALPHABET_PREFERRED_TICKERS))
                       if ticker in watched and ticker in ALPHABET_SHARE_CLASSES
                       else fetch_recent_news(ticker, company, 168))
            successful += 1
            for item in fetched:
                received += 1
                from news_event_timing import supplier_bankruptcy_subject
                debtor = supplier_bankruptcy_subject(item['title'])
                compound = None
                if debtor is not None:
                    verified = _notification_subject(item, ticker, company, watchlist=True)
                else:
                    compound = compound_subjects(item, ticker, identities)
                    verified = bool(compound) or _headline_verifies_ticker(
                        ticker, identities[ticker], str(item.get("title") or ""))
                    if not verified and ticker in watched and (editorial or ticker in WATCHLIST_COMPANY_ALIASES):
                        verified = _notification_subject(item, ticker, company, watchlist=True)
                if not verified:
                    rejected_assignment += 1
                    continue
                excerpt = _strip_markup(item.get('source_excerpt') or '')[:2000]
                release = ''
                # Only the queried, headline-verified debtor is covered. The
                # supplier's publisher-related customer tickers are not filers.
                related = [ticker] if debtor is not None else compound or item.get('provider_tickers') or [ticker]
                sparse_release = enrich_releases and source_reason({**item, 'source_facts_json': _json({
                    'source_excerpt': excerpt})})
                watchlist_release = editorial and wire_integration_headline(item['title']) and any(
                        _notification_subject(item, symbol, watched[symbol], watchlist=True)
                        and decision(item, symbol, watched[symbol])[0] == 'watchlist_material_fact_missing'
                        for symbol in sorted(watched.keys() & set(related))
                    )
                if editorial and not excerpt and not watchlist_release:
                    from news_source_signals import issuer_action
                    issuers = {member for value in related
                               for member in watchlist_issuer_tickers(value, title=item['title'])}
                    watchlist_release = any(issuer_action(item['title'], lambda part: _headline_verifies_ticker(
                        symbol, watched[symbol], part, watchlist=True)) for symbol in watched.keys() & issuers)
                from news_event_timing import clinical_trial_recap, guidance_claim
                from news_fiscal_context import unanchored_result
                # A secondary result recap is held unless the bounded primary
                # wire verifier establishes the same release. Try that verifier
                # for fresh wire candidates even when Yahoo has a short summary.
                from news_quality import unvetoed_public_flow
                recap_release = (editorial or unvetoed_public_flow()) and (
                    clinical_trial_recap(item['title']) or guidance_claim(item['title'])
                    or unanchored_result(item['title'], excerpt))
                if sparse_release or watchlist_release or recap_release:
                    candidate = {**item, 'source_excerpt': ''} if sparse_release or recap_release else item
                    if key := yahoo_press_release.candidate(candidate):
                        if key not in release_attempts and len(release_attempts) < 3:
                            release_attempts[key] = yahoo_press_release.load(key)
                        release = release_attempts.get(key, '')
                output.append({**item, "provider": "yahoo_priority", "tickers": related, "scope": "universe",
                               "source_excerpt": release or excerpt,
                               "source_kind": (yahoo_press_release.SOURCE_KIND if release else
                                               "headline_summary" if excerpt else "headline_metadata"),
                               "headline_only": not bool(release),
                               "news_category": "company"})
        except Exception as exc:
            if "429" in str(exc):
                raise ProviderRateLimited("Yahoo HTTP 429", 1800) from exc
            errors.append(f"{ticker}:{type(exc).__name__}")
    if errors and not output:
        raise RuntimeError(";".join(errors[:5]))
    checkpoint['yahoo_last_cycle']={'completed_at':_z(), 'requests':attempted,
        'successful':successful,'errors':len(errors),'duration_seconds':round(time.monotonic()-started,3),
        'fresh_headlines':len({item['url'] for item in output if 0 <= float(item.get('age_hours',999)) < 6})}
    return {"items": output, "checkpoint": checkpoint,
            "metrics": {"received": received, "rejected_assignment": rejected_assignment},
            "errors": errors, "status": "degraded" if errors else "ok",
            "coverage": coverage + (f"; partial errors={len(errors)}" if errors else "")}


def _fetch_existing_market(state: dict[str, Any], at: datetime) -> dict[str, Any]:
    conn = get_db_connection(); cur = conn.cursor()
    cur.execute("""SELECT m.category,m.items_json,m.created_at FROM market_news_snapshots m
                   JOIN (SELECT category,MAX(id) id FROM market_news_snapshots GROUP BY category) x ON x.id=m.id""")
    rows = [dict(row) for row in cur.fetchall()]; conn.close()
    output = []
    for row in rows:
        for item in _loads(row["items_json"], []):
            url, title = _canonical_url(item.get("url", "")), _strip_markup(item.get("title", ""))
            published = (_published_time(item.get("time_published")) or
                         _published_time(item.get("published_at")))
            if title and url and published:
                output.append({"provider": "existing_market", "publisher": str(item.get("source") or row["category"]),
                               "title": title[:500], "url": url,
                               "published_at": _z(published),
                               "source_excerpt": "", "tickers": [], "scope": "market",
                               "source_kind": "headline_metadata", "headline_only": True,
                               "news_category": "macro"})
    return {"items": output, "coverage": "Latest cached broad-market snapshots from the existing AI-Trader feed"}


PROVIDERS: dict[str, Callable[[dict[str, Any], datetime], dict[str, Any]]] = {
    "telegram_channels": fetch_telegram_news,
    "ecb": _fetch_ecb,
    "global_voices": _fetch_global_voices,
    "sec_edgar": _fetch_sec,
    "federal_reserve": _fetch_federal_reserve,
    "bls": _fetch_bls,
    "bea": _fetch_bea,
    "fda": _fetch_fda,
    "ftc": _fetch_ftc,
    "doj": _fetch_doj,
    "eia": _fetch_eia,
    "yahoo_priority": _fetch_yahoo_priority,
    "existing_market": _fetch_existing_market,
}


def _provider_cadence(name: str) -> int:
    cfg = feed_settings()
    if name == 'telegram_channels':
        from telegram_news_reader import streaming_enabled
        if streaming_enabled():
            return 60
    return cfg["yahoo_cadence"] if name == "yahoo_priority" else cfg["cadence"]


def initialize_providers(at: datetime | None = None) -> None:
    stamp = _z(at)
    conn = get_db_connection(); cur = conn.cursor()
    # Retain provider history, but removed adapters must not look active in UI.
    placeholders = ','.join('?' for _ in PROVIDERS)
    cur.execute(f"""UPDATE scanner_news_providers SET status='retired',error=NULL
        WHERE provider NOT IN ({placeholders}) AND status!='retired'""", tuple(PROVIDERS))
    for name in PROVIDERS:
        cur.execute("SELECT provider FROM scanner_news_providers WHERE provider=?", (name,))
        if not cur.fetchone():
            cur.execute("""INSERT INTO scanner_news_providers(provider,status,next_check_at,cadence_seconds,coverage,checkpoint_json)
                           VALUES(?, 'waiting', ?, ?, 'Not collected yet', '{}')""", (name, stamp, _provider_cadence(name)))
    conn.commit(); conn.close()


def _scope_context(cur, tickers: list[str], published_at: str, *, title: str) -> tuple[str, int | None, list[int]]:
    if not tickers:
        return "market", None, []
    placeholders = ",".join("?" for _ in tickers)
    cur.execute(f"SELECT id,ticker,opened_at FROM scanner_trades WHERE status='open' AND is_shadow=0 AND ticker IN ({placeholders})", tuple(tickers))
    # Entry review may reuse recent pre-entry information, but an old feed
    # archive must not become a fresh open-position alert after restart.
    overlap = timedelta(hours=2)
    trades = [dict(row) for row in cur.fetchall()
              if _parse_time(published_at) >= _parse_time(row["opened_at"]) - overlap]
    cur.execute(f"SELECT id FROM scanner_signals WHERE status IN ('ACTIVE','PENDING_ENTRY','ENTERED') AND ticker IN ({placeholders}) ORDER BY id DESC LIMIT 1", tuple(tickers))
    signal = cur.fetchone()
    watch_tickers = sorted({member for ticker in tickers for member in watchlist_issuer_tickers(ticker, title=title)})
    watch_slots = ",".join("?" for _ in watch_tickers)
    cur.execute(f"SELECT ticker FROM scanner_news_watchlist WHERE enabled=1 AND ticker IN ({watch_slots}) LIMIT 1",
                tuple(watch_tickers))
    watched = cur.fetchone()
    if trades:
        return "open_position", int(signal["id"]) if signal else None, [int(row["id"]) for row in trades]
    if signal:
        return "active_signal", int(signal["id"]), []
    if watched:
        return "watchlist", None, []
    return "universe", None, []


def _begin_news_ingestion(cursor) -> None:
    if using_postgres():
        # Serialize shared article/source/job writes without queuing behind
        # unrelated portfolio accounting transactions.
        cursor.execute("SELECT pg_advisory_xact_lock(719329, 4)")
    else:
        begin_write_transaction(cursor)


def _news_write_batches(items):
    # Commit each small PostgreSQL batch so the next source or analysis writer
    # can acquire the shared lock. SQLite retains its original transaction.
    size = NEWS_WRITE_BATCH_SIZE if using_postgres() else max(1, len(items))
    for offset in range(0, len(items), size):
        yield items[offset:offset + size]


def _prepare_telegram_items(items):
    if not any(item.get('provider') == 'telegram_channels' for item in items):
        return items
    from telegram_stock_mapping import match_stocks

    companies = {}
    try:
        members = json.loads((ROOT / '.runtime/stock-universe.json').read_text(encoding='utf-8'))['members']
        companies.update({symbol: value.get('company', '') for symbol, value in members.items()})
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with get_db_connection() as conn:
        for table in ('scanner_trades', 'scanner_signals', 'scanner_news_watchlist'):
            for row in conn.execute(f'SELECT ticker,company FROM {table}'):
                companies[row['ticker']] = row['company'] or companies.get(row['ticker'], '')

    prepared = []
    for item in items:
        if item.get('provider') == 'telegram_channels':
            headline = _strip_markup(item.get('title', ''))[:500]
            evidence = match_stocks(headline + '\n' + str(item.get('source_excerpt') or ''), companies)
            item = {**item, 'tickers': list(evidence), 'ticker_evidence': evidence}
        prepared.append(item)
    return prepared


def ingest_items(items: list[dict[str, Any]], at: datetime | None = None) -> dict[str, int]:
    if not items:
        return dict(received=0, inserted=0, sources=0, linked=0, duplicates=0,
                    rejected_invalid=0, rejected_date=0)
    # Human-requested all-topic Trump notifications are not financial news AI
    # jobs, scanner evidence or a relevance/materiality exception for other feeds.
    from trump_truth_posts import KIND, ingest as ingest_trump
    from trump_telegram_channel import KIND as CHANNEL_KIND
    special = [item for item in items if item.get('source_kind') in {KIND,CHANNEL_KIND}]
    if special:
        # Genuine media is observed AFTER the existing reader's bounded
        # download, not at its pre-fetch cycle clock. Preserve actual clocks;
        # future/unbound packets still fail valid_item against this real clock.
        # _now is injectable for deterministic offline fixtures. Ordinary news
        # ingestion and old text-only relay snapshots retain their original at.
        observed_at = _now() if any(isinstance(x.get('media'),dict) and
            x['media'].get('status')=='available' for x in special) else at
        counts = ingest_trump(special, observed_at)
        ordinary = [item for item in items if item.get('source_kind') not in {KIND,CHANNEL_KIND}]
        if ordinary:
            regular = ingest_items(ordinary, at)
            for key in counts:
                counts[key] += regular.get(key, 0)
        return counts
    from news_events.control import active
    if active():
        from news_events.runtime import ingest_items as canonical_ingest
        return canonical_ingest(items, at)
    current = _now(at)
    counts = Counter()
    for batch in _news_write_batches(_prepare_telegram_items(items)):
        with get_db_connection() as conn:
            cur = conn.cursor()
            _begin_news_ingestion(cur)
            counts.update(_ingest_regular_items(cur, batch, current))
    return dict(counts)


def _existing_news_ids(cur, items):
    """Scan legacy URL columns once per batch, then reuse indexed article IDs."""
    urls = sorted({_canonical_url(item.get("url", "")) for item in items})
    keys = set()
    for item in items:
        tickers = sorted({str(value).upper().replace(".", "-") for value in item.get("tickers") or []
                          if re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]{0,9}", str(value))})
        keys.add(_canonical_key({**item, "title": _strip_markup(item.get("title", ""))[:500],
                                 "url": _canonical_url(item.get("url", "")), "tickers": tickers}))
    keys = sorted(keys)
    url_slots = ",".join("?" for _ in urls)
    key_slots = ",".join("?" for _ in keys)
    by_url, by_key = {}, {}
    for row in cur.execute(f"SELECT id,url,canonical_key FROM scanner_news "
                           f"WHERE url IN ({url_slots}) OR canonical_key IN ({key_slots}) ORDER BY id",
                           (*urls, *keys)):
        by_url.setdefault(row["url"], row["id"])
        by_key.setdefault(row["canonical_key"], row["id"])
    for row in cur.execute(f"SELECT news_id,url FROM scanner_news_sources WHERE url IN ({url_slots})",
                           tuple(urls)):
        by_url[row["url"]] = min(by_url.get(row["url"], row["news_id"]), row["news_id"])
    return by_url, by_key


def _with_report_findings(facts):
    from news_public_facts import finding_evidence

    findings = finding_evidence(facts.get('title'), facts.get('source_excerpt'))
    if findings:
        return {**facts, 'report_findings': findings}
    if 'report_findings' in facts:
        return {key: value for key, value in facts.items() if key != 'report_findings'}
    return facts


def _ingest_regular_items(cur, items: list[dict[str, Any]], current: datetime) -> dict[str, int]:
    from news_events.yahoo_press_release import SOURCE_KIND as WIRE_RELEASE
    from news_public_facts import MISSING, enabled as require_public_facts, retained_report_excerpt, source_reason

    stamp = _z(current)
    complete_reports = require_public_facts()
    inserted = sources = linked = duplicates = rejected_invalid = rejected_date = 0
    by_url, by_key = _existing_news_ids(cur, items)
    for raw in items:
        item = dict(raw)
        item["title"] = _strip_markup(item.get("title", ""))[:500]
        item["url"] = _canonical_url(item.get("url", ""))
        item["tickers"] = sorted({str(value).upper().replace(".", "-") for value in item.get("tickers") or []
                                    if re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]{0,9}", str(value))})
        if not item["title"] or not item["url"] or not item.get("provider") or not item.get("publisher"):
            rejected_invalid += 1
            continue
        published = _published_time(item.get("published_at"))
        if published is None:
            rejected_date += 1
            continue
        item["published_at"] = _z(published)
        content_available = ("headline_and_feed_summary" if item.get("source_excerpt") else "headline_only")
        if item["provider"] == "yahoo_priority" and item.get("source_kind") == WIRE_RELEASE:
            content_available = WIRE_RELEASE
        max_age = timedelta(hours=_int_env("STOCK_SCANNER_NEWS_FEED_MAX_AGE_HOURS", 168, 24, 720))
        if published < current - max_age or published > current + timedelta(minutes=10):
            rejected_date += 1
            continue
        canonical, source_key, version = _canonical_key(item), _source_key(item), _event_version(item)
        scope, signal_id, trade_ids = _scope_context(cur, item["tickers"], item["published_at"], title=item["title"])
        # A syndicated source URL can belong to a canonical article whose
        # primary URL differs. Look in the source ledger as well, otherwise a
        # provider changing its headline creates a second visible article.
        matches = [value for value in (by_key.get(canonical), by_url.get(item["url"])) if value is not None]
        existing = (cur.execute("SELECT * FROM scanner_news WHERE id=?", (min(matches),)).fetchone()
                    if matches else None)
        if existing:
            duplicates += 1
            news_id = int(existing["id"])
            old_version = existing["content_hash"]
            # Same direct URL with revised source metadata is a new version of
            # the same event. Keep the original row/source links, but requeue
            # only when the published facts have actually changed.
            old_facts = _loads(existing["source_facts_json"], {})
            same_published_content = (
                # Pre-upgrade hashes include credits. Compare both retained and
                # incoming facts so a footer edit never resets an existing job.
                _article_title(str(old_facts.get("title") or existing["title"] or "")) == _article_title(item["title"])
                and _version_excerpt(existing["provider"], old_facts.get("source_excerpt"))
                == _version_excerpt(item["provider"], item.get("source_excerpt"))
            )
            # Missing excerpt in a refresh is not a correction of known facts.
            # Changed titles and nonempty corrections still create revisions.
            excerpt_missing_on_refresh = (
                _article_title(str(old_facts.get("title") or existing["title"] or "")) == _article_title(item["title"])
                and bool(str(old_facts.get("source_excerpt") or "").strip())
                and not str(item.get("source_excerpt") or "").strip()
            )
            wire_missing_on_refresh = (old_facts.get("content_available") == WIRE_RELEASE
                                       and content_available != WIRE_RELEASE
                                       and _article_title(existing["title"]) == _article_title(item["title"]))
            retained_finding_missing_on_refresh = (old_facts.get('excerpt_from_retained_release') is True
                and item['title'] == existing['title'] and item['published_at'] == existing['published_at']
                and source_reason({'title': item['title'], 'source_facts_json': _json({
                    'source_excerpt': item.get('source_excerpt') or ''})}) == MISSING)
            if (old_version and old_version != version and not same_published_content
                    and not excerpt_missing_on_refresh and not wire_missing_on_refresh
                    and not retained_finding_missing_on_refresh
                    and _canonical_url(existing["url"]) == item["url"]):
                if existing["provider"] == "telegram_channels" and "eurozone" in existing["title"].lower():
                    from news_eurozone_cpi import split_before_edit

                    split_before_edit(cur, existing)
                facts = {"title": item["title"], "source_excerpt": item.get("source_excerpt") or "",
                         "publisher": item["publisher"], "published_at": item["published_at"],
                         "ticker_evidence": item.get('ticker_evidence', {}),
                         "news_category": item.get("news_category") or "company",
                         "content_available": content_available}
                cur.execute("""UPDATE scanner_news SET title=?,source_facts_json=?,content_hash=?,
                    source_kind=?,headline_only=?,
                    analysis_status='pending_analysis',title_he=NULL,summary_he=NULL,sentiment=NULL,materiality=NULL,
                    interpretation_he=NULL,analyzed_at=NULL,updated_at=? WHERE id=?""",
                    (item["title"], _json(_with_report_findings(facts)), version, item.get("source_kind") or "headline_metadata",
                     int(item.get("headline_only", True)), stamp, news_id))
                cur.execute("""UPDATE scanner_news_jobs SET status='pending',attempts=0,next_attempt_at=?,
                    last_error=NULL,updated_at=? WHERE news_id=?""", (stamp, stamp, news_id))
            elif not old_version:
                cur.execute("""UPDATE scanner_news SET canonical_key=COALESCE(canonical_key,?),
                    provider=COALESCE(provider,?),original_publisher=COALESCE(original_publisher,publisher),
                    collected_at=COALESCE(collected_at,fetched_at),source_kind=COALESCE(source_kind,?),
                    source_facts_json=COALESCE(source_facts_json,?),verified_tickers_json=COALESCE(verified_tickers_json,?),
                    content_hash=? WHERE id=?""",
                    (canonical, item["provider"], item.get("source_kind") or "headline_metadata",
                     _json(_with_report_findings({"title": existing["title"], "source_excerpt": item.get("source_excerpt") or "",
                            "publisher": existing["publisher"], "published_at": existing["published_at"],
                            "news_category": item.get("news_category") or "company",
                            "content_available": content_available})),
                     _json(item["tickers"]), version, news_id))
        else:
            ticker = item["tickers"][0] if item["tickers"] else None
            fingerprint = _sha(f"news|{canonical}")
            facts = {"title": item["title"], "source_excerpt": item.get("source_excerpt") or "",
                     "publisher": item["publisher"], "published_at": item["published_at"],
                     "ticker_evidence": item.get('ticker_evidence', {}),
                     "news_category": item.get("news_category") or "company",
                     "content_available": content_available}
            cur.execute("""INSERT INTO scanner_news(fingerprint,signal_id,ticker,scope,title,publisher,url,published_at,
                analysis_status,fetched_at,provider,canonical_key,original_publisher,collected_at,source_kind,headline_only,
                source_facts_json,verified_tickers_json,alternate_sources_json,content_hash,updated_at,news_category)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (fingerprint, signal_id, ticker, scope, item["title"], item["publisher"], item["url"], item["published_at"],
                 "pending_analysis", stamp, item["provider"], canonical, item["publisher"], stamp,
                 item.get("source_kind") or "headline_metadata", 1 if item.get("headline_only", True) else 0,
                 _json(_with_report_findings(facts)), _json(item["tickers"]), "[]", version, stamp,
                 item.get("news_category") or ("macro" if not item["tickers"] else "company")))
            news_id = int(cur.lastrowid); inserted += 1
            priority = 100 if scope == "open_position" else 80 if scope == "watchlist" else 70 if scope == "active_signal" else 20 if scope == "market" else 40
            cur.execute("""INSERT INTO scanner_news_jobs(news_id,priority,status,next_attempt_at,created_at,updated_at)
                           VALUES(?,?,'pending',?,?,?)""", (news_id, priority, stamp, stamp, stamp))
        by_key.setdefault(canonical, news_id)
        by_url.setdefault(item["url"], news_id)
        cur.execute("SELECT id,raw_metadata_json FROM scanner_news_sources WHERE provider=? AND url=?", (item["provider"], item["url"]))
        existing_source = cur.fetchone()
        from news_source_metadata import retain
        previous_source = _loads(existing_source['raw_metadata_json'], {}) if existing_source else {}
        source_metadata=retain({**item,'original_url':raw.get('url',item['url'])},
                               previous_source,collected_at=stamp)
        if not existing_source:
            cur.execute("""INSERT INTO scanner_news_sources(news_id,source_key,provider,publisher,url,published_at,collected_at,
                        source_kind,headline_only,raw_metadata_json) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (news_id, source_key, item["provider"], item["publisher"], item["url"], item["published_at"], stamp,
                         item.get("source_kind") or "headline_metadata", 1 if item.get("headline_only", True) else 0,
                         _json(source_metadata)))
            sources += 1
        else:
            cur.execute("""UPDATE scanner_news_sources SET published_at=?,collected_at=?,raw_metadata_json=?
                           WHERE id=?""", (item["published_at"], stamp,
                                           _json(source_metadata), existing_source["id"]))
        if (complete_reports and existing and item['url'] != existing['url']
                and source_metadata.get('source_excerpt') != previous_source.get('source_excerpt')
                and source_reason(dict(existing)) == MISSING
                and retained_report_excerpt(dict(existing), {**item, 'source_kind': item.get('source_kind')},
                                            source_metadata)):
            # A natural source update can wake a factual hold early. The normal
            # analyzer still checks freshness, agreement and the precise version.
            cur.execute("""UPDATE scanner_news_jobs SET next_attempt_at=?,updated_at=?
                WHERE news_id=? AND status='retry' AND last_error=? AND next_attempt_at>?""",
                (stamp, stamp, news_id, MISSING, stamp))
        for trade_id in trade_ids:
            cur.execute("""INSERT INTO scanner_trade_news(trade_id,news_id,linked_at)
                VALUES(?,?,?) ON CONFLICT(trade_id,news_id) DO NOTHING""", (trade_id, news_id, stamp))
            linked += cur.rowcount
        cur.execute("SELECT provider,publisher,url,published_at FROM scanner_news_sources WHERE news_id=? ORDER BY id", (news_id,))
        alternates = [dict(row) for row in cur.fetchall()]
        precedence = {"market": 0, "universe": 1, "active_signal": 2, "watchlist": 3, "open_position": 4}
        final_scope = scope
        if existing and precedence.get(existing["scope"], 0) > precedence.get(scope, 0):
            final_scope = existing["scope"]
        cur.execute("UPDATE scanner_news SET scope=?,signal_id=COALESCE(signal_id,?),alternate_sources_json=?,updated_at=? WHERE id=?",
                    (final_scope, signal_id, _json(alternates), stamp, news_id))
        if existing and not existing['content_hash'] and item['tickers']:
            # Scanner translation rows were previously stranded outside the
            # analysis queue. Only caller-verified source identities enter here.
            cur.execute("""UPDATE scanner_news SET verified_tickers_json=?,headline_only=?,
                analysis_status=CASE WHEN analysis_status IN ('pending_translation','translated')
                    THEN 'pending_analysis' ELSE analysis_status END WHERE id=?""",
                        (_json(item['tickers']), int(item.get('headline_only', True)), news_id))
            cur.execute("SELECT analysis_status FROM scanner_news WHERE id=?", (news_id,))
            if cur.fetchone()['analysis_status'] == 'pending_analysis':
                cur.execute("SELECT id FROM scanner_news_jobs WHERE news_id=?", (news_id,))
                if not cur.fetchone():
                    priority = 100 if final_scope == 'open_position' else 80 if final_scope == 'watchlist' else 40
                    cur.execute("""INSERT INTO scanner_news_jobs(news_id,priority,status,next_attempt_at,created_at,updated_at)
                        VALUES(?,?,'pending',?,?,?)""", (news_id, priority, stamp, stamp, stamp))
        if item['tickers']:
            cur.execute('SELECT verified_tickers_json FROM scanner_news WHERE id=?', (news_id,))
            verified = set(_loads(cur.fetchone()['verified_tickers_json'], [])) | set(item['tickers'])
            cur.execute('UPDATE scanner_news SET verified_tickers_json=? WHERE id=?', (_json(sorted(verified)), news_id))
            if existing and existing['scope'] == 'market' and final_scope != 'market':
                # A newly identified issuer must get the normal company review
                # even if its earlier tickerless copy failed market admission.
                cur.execute("""UPDATE scanner_news_jobs SET status='pending',next_attempt_at=?,last_error=NULL,updated_at=?
                    WHERE news_id=? AND status='done' AND last_error='public_quality_market_fact_missing'""",
                            (stamp, stamp, news_id))
                if cur.rowcount:
                    cur.execute("UPDATE scanner_news SET analysis_status='pending_analysis',updated_at=? WHERE id=?",
                                (stamp, news_id))
        if not existing and item['provider'] in {'bea', 'ecb'} and final_scope == 'market':
            _publish_official_macro(cur, news_id, item, current, stamp)
    return {"received": len(items), "inserted": inserted, "sources": sources, "linked": linked,
            "duplicates": duplicates, "rejected_invalid": rejected_invalid, "rejected_date": rejected_date}


def _update_provider(name: str, status: str, at: datetime, cadence: int, coverage: str,
                     state: dict[str, Any], result: dict[str, Any] | None = None,
                     error: str | None = None, retry_seconds: int | None = None) -> None:
    result = result or {}
    delay = retry_seconds or cadence
    next_check = _z(at + timedelta(seconds=delay))
    success = status in {"ok", "no_new", "not_modified", "degraded"}
    checkpoint = result.get("checkpoint") or _loads(state.get("checkpoint_json"), {})
    metrics = result.get("metrics") or {}
    received = int(metrics.get("received", result.get("received", 0)) or 0)
    ingested = int(metrics.get("ingested", result.get("inserted", 0)) or 0)
    duplicates = int(metrics.get("duplicates", result.get("duplicates", 0)) or 0)
    rejected_assignment = int(metrics.get("rejected_assignment", 0) or 0)
    rejected_date = int(metrics.get("rejected_date", result.get("rejected_date", 0)) or 0)
    failed = status in {"error", "rate_limited", "config_required", "degraded"}
    if failed:
        import logging
        logging.getLogger(__name__).warning('News provider=%s status=%s retry_seconds=%s detail=%s',
                                           name,status,delay,error)
    conn = get_db_connection(); cur = conn.cursor()
    cur.execute("""UPDATE scanner_news_providers SET status=?,last_attempt_at=?,last_success_at=?,next_check_at=?,
        cadence_seconds=?,coverage=?,checkpoint_json=?,etag=?,last_modified=?,consecutive_failures=?,rate_limit_until=?,error=?
        ,last_received_count=?,last_ingested_count=?,last_duplicate_count=?,last_rejected_assignment_count=?,
        last_rejected_date_count=?,total_failures=COALESCE(total_failures,0)+?
        WHERE provider=?""",
        (status, _z(at), _z(at) if success else state.get("last_success_at"), next_check, cadence,
         coverage[:500], _json(checkpoint), result.get("etag") or state.get("etag"),
         result.get("last_modified") or state.get("last_modified"),
         0 if success and status != "degraded" else int(state.get("consecutive_failures") or 0) + 1,
         next_check if status == "rate_limited" else None, error[:500] if error else None,
         received, ingested, duplicates, rejected_assignment, rejected_date, int(failed), name))
    conn.commit(); conn.close()


def _reconcile_source_publication_times(provider: str, items: list[dict[str, Any]], at: datetime) -> int:
    """Correct previously collected feed rows when the official date differs.

    This is especially important for Atom feeds: older BLS releases were once
    assigned collection time. Preserve the rows but remove stale items from
    the fresh-analysis queue and verified sentiment display.
    """
    candidates = []
    for item in items:
        published = _published_time(item.get("published_at"))
        url = _canonical_url(item.get("url", ""))
        if published and url:
            candidates.append((published, url))
    if not candidates:
        return 0
    changed = 0
    for batch in _news_write_batches(candidates):
        with get_db_connection() as conn:
            cur = conn.cursor()
            _begin_news_ingestion(cur)
            urls = [url for _, url in batch]
            slots = ",".join("?" for _ in urls)
            known = {row["url"]: row for row in cur.execute(
                "SELECT id,url,published_at,source_facts_json,content_hash,analysis_status "
                f"FROM scanner_news WHERE provider=? AND url IN ({slots})", (provider, *urls))}
            for published, url in batch:
                row = known.get(url)
                if not row:
                    continue
                date_changed = abs((published - _parse_time(row["published_at"])).total_seconds()) >= 60
                facts = _loads(row["source_facts_json"], {})
                facts["published_at"] = _z(published)
                stale = published < at - timedelta(hours=_int_env("STOCK_SCANNER_NEWS_FEED_MAX_AGE_HOURS", 168, 24, 720))
                if not date_changed and (not stale or row["analysis_status"] == "stale_skipped"):
                    continue
                cur.execute("""UPDATE scanner_news SET published_at=?,source_facts_json=?,analysis_status=CASE WHEN ? THEN 'stale_skipped' ELSE analysis_status END,
                               updated_at=? WHERE id=?""", (_z(published), _json(facts), stale, _z(at), row["id"]))
                cur.execute("UPDATE scanner_news_sources SET published_at=? WHERE news_id=? AND provider=? AND url=?",
                            (_z(published), row["id"], provider, url))
                if stale:
                    cur.execute("UPDATE scanner_news_jobs SET status='stale_skipped',updated_at=? WHERE news_id=?",
                                (_z(at), row["id"]))
                changed += int(date_changed or stale)
    return changed


def bridge_scanner_news(at: datetime | None = None) -> dict[str, int]:
    """Reuse already collected scanner news; no provider/AI calls or old replay.

    Source identity must be verified again, never trust a scan's ticker alone.
    Unchanged promoted stories have a provider and are not selected twice.
    """
    current = _now(at)
    cutoff = current - timedelta(hours=feed_settings()['scan_bridge_max_age'])
    boundary = os.getenv('TELEGRAM_NEWS_NOT_BEFORE', '').strip()
    if boundary:
        cutoff = max(cutoff, _parse_time(boundary))
    conn = get_db_connection()
    rows = [dict(r) for r in conn.execute("""SELECT n.*,c.company
        FROM scanner_news n LEFT JOIN
            (SELECT ticker,MAX(company) company FROM scanner_candidates GROUP BY ticker) c
            ON c.ticker=n.ticker
        WHERE n.provider IS NULL AND n.scope='universe'
          AND n.analysis_status IN ('pending_translation','translated')
        ORDER BY n.id DESC LIMIT 500""").fetchall()]
    conn.close()
    items = []
    for row in rows:
        published = _published_time(row['published_at'])
        if not published or published < cutoff or published > current + timedelta(minutes=10):
            continue
        if not _headline_verifies_ticker(row['ticker'], row['company'] or '', row['title']):
            continue
        facts = _loads(row.get('source_facts_json'), {})
        excerpt = _strip_markup(facts.get('source_excerpt') or '')[:2000]
        items.append({**row, 'provider': 'scanner_yahoo', 'tickers': [row['ticker']],
                      'source_excerpt': excerpt, 'source_kind': 'headline_summary' if excerpt else 'headline_metadata',
                      'headline_only': True, 'news_category': 'company'})
    grouped = {}
    for item in items:
        key = _canonical_url(item['url'])
        if key in grouped:
            grouped[key]['tickers'] = sorted(set(grouped[key]['tickers'] + item['tickers']))
        else:
            grouped[key] = item
    result = ingest_items(list(grouped.values()), current) if items else {'received': 0, 'inserted': 0, 'linked': 0}
    # Older per-ticker scanner rows may share one article. Preserve them as
    # explicit duplicates rather than enqueueing/re-promoting them each cycle.
    if items:
        conn = get_db_connection()
        for item in items:
            canonical = conn.execute('SELECT id FROM scanner_news WHERE url=? AND provider IS NOT NULL ORDER BY id LIMIT 1',
                                     (_canonical_url(item['url']),)).fetchone()
            if canonical and canonical['id'] != item['id']:
                conn.execute("""UPDATE scanner_news SET analysis_status='duplicate_event',duplicate_of=?
                    WHERE id=? AND provider IS NULL AND analysis_status IN ('pending_translation','translated')""",
                             (canonical['id'], item['id']))
        conn.commit(); conn.close()
    return {'examined': len(rows), 'verified': len(items), 'linked': result['linked']}


def run_feed_cycle(provider_fetchers: dict[str, Callable[[dict[str, Any], datetime], dict[str, Any]]] | None = None,
                   at: datetime | None = None, force: bool = False, *,
                   telegram_stream: bool = False) -> dict[str, Any]:
    if telegram_stream and set(provider_fetchers or ()) != {'telegram_channels'}:
        raise ValueError('telegram_stream_requires_channel_result')
    current = _now(at)
    initialize_providers(current)
    fetchers = provider_fetchers or PROVIDERS
    summary = {"providers_checked": 0, "providers_skipped_backoff": 0, "items_inserted": 0,
               "sources_added": 0, "errors": [], "providers": {}}
    if provider_fetchers is None:
        # Reuse collected data even when Yahoo is in backoff; analysis is still
        # performed by the independent bounded AI worker, not this feed loop.
        try:
            summary['scanner_bridge'] = bridge_scanner_news(current)
        except Exception as exc:
            summary['errors'].append('scanner_bridge:' + type(exc).__name__)
    healthy_waiting = False
    for name, fetcher in fetchers.items():
        if provider_fetchers is None and name == 'telegram_channels':
            from telegram_news_reader import streaming_enabled
            if streaming_enabled():
                continue  # Single session owner: stream plus cursor catch-up.
        conn = get_db_connection(); cur = conn.cursor()
        cur.execute("SELECT * FROM scanner_news_providers WHERE provider=?", (name,)); row = cur.fetchone(); conn.close()
        if not row:
            continue
        state = dict(row); cadence = _provider_cadence(name)
        if not force and _parse_time(state["next_check_at"]) > current:
            if (state["status"] in {"ok", "no_new", "not_modified"}
                    and _parse_time(state["last_success_at"], datetime.min.replace(tzinfo=UTC))
                    >= current - timedelta(seconds=2 * cadence)):
                healthy_waiting = True
            summary["providers_skipped_backoff"] += 1
            summary["providers"][name] = {"status": "backoff_not_checked"}
            continue
        summary["providers_checked"] += 1
        try:
            result = fetcher(state, current)
            _reconcile_source_publication_times(name, result.get("items") or [], current)
            counts = ingest_items(result.get("items") or [], current)
            metrics = dict(result.get("metrics") or {})
            metrics.setdefault("received", counts["received"])
            metrics.update({"ingested": counts["inserted"], "duplicates": counts["duplicates"],
                            "rejected_date": counts["rejected_date"],
                            "rejected_invalid": counts["rejected_invalid"]})
            result["metrics"] = metrics
            summary["items_inserted"] += counts["inserted"]
            summary["sources_added"] += counts["sources"]
            partial_errors = list(result.get("errors") or [])
            status = str(result.get("status") or "")
            if partial_errors:
                status = "degraded"
                summary["errors"].append(f"{name}:degraded")
            elif status not in {"degraded", "not_modified", "no_new"}:
                status = "ok" if counts["inserted"] else "no_new"
            if status == "not_modified":
                summary["providers"][name] = {"status": status, **metrics}
            else:
                summary["providers"][name] = {"status": status, **metrics}
            _update_provider(name, status, current, cadence, result.get("coverage") or state["coverage"], state,
                             result, error=";".join(partial_errors[:5]) if partial_errors else None,
                             retry_seconds=max(cadence, int(result.get("retry_seconds") or 0)) or None)
        except ProviderRateLimited as exc:
            summary["errors"].append(f"{name}:rate_limited")
            summary["providers"][name] = {"status": "rate_limited"}
            _update_provider(name, "rate_limited", current, cadence, state["coverage"], state,
                             error=str(exc), retry_seconds=max(cadence, exc.retry_after))
        except ValueError as exc:
            status = "config_required" if name in {"sec_edgar", "telegram_channels"} else "error"
            summary["errors"].append(f"{name}:{status}")
            summary["providers"][name] = {"status": status}
            _update_provider(name, status, current, cadence, state["coverage"], state,
                             error=str(exc), retry_seconds=3600 if status == "config_required" else cadence)
        except Exception as exc:
            failures = int(state.get("consecutive_failures") or 0) + 1
            retry = min(3600, cadence * (2 ** min(failures, 4)))
            summary["errors"].append(f"{name}:{type(exc).__name__}")
            summary["providers"][name] = {"status": "error"}
            _update_provider(name, "error", current, cadence, state["coverage"], state,
                             error=str(exc)[:1500] if isinstance(exc, RuntimeError) else __import__('retry_policy').detail(exc), retry_seconds=retry)
    if telegram_stream:
        # The stream records news_stream; the scheduled feed owns news_feed and
        # canonical provider polling at their configured cadence.
        return summary
    from scanner_engine import set_service_status
    source_succeeded = any(item.get("status") in {"ok", "no_new", "not_modified"}
                           for item in summary["providers"].values())
    if summary["providers_checked"] == 0 and not summary["errors"]:
        service_status = "backoff"
    elif summary["errors"] and not source_succeeded and not healthy_waiting and not any(
            item.get("status") == "degraded" for item in summary["providers"].values()):
        service_status = "error"
    elif summary["errors"]:
        service_status = "degraded"
    elif summary["items_inserted"] == 0 and any(item.get("status") == "not_modified" for item in summary["providers"].values()):
        service_status = "not_modified"
    elif summary["items_inserted"] == 0:
        service_status = "no_new"
    else:
        service_status = "ok"
    set_service_status("news_feed", service_status,
                       f"checked={summary['providers_checked']} inserted={summary['items_inserted']} errors={','.join(summary['errors'])}",
                       success=source_succeeded)
    from news_events.control import active
    if active():
        from news_events.runtime import pipeline
        from news_events.provider_config import collect
        summary['canonical_providers']=collect(pipeline(),current)
    # Original-release parsing is a bounded feed-worker job, never a UI/scan
    # request, LLM job, or transaction covering HTTP. OFF/bridge do no DB/network.
    if provider_fetchers is None:
        try:
            from earnings_releases import produce
            summary['earnings_releases'] = produce()
        except Exception as exc:
            summary['earnings_releases'] = {'status': 'degraded', 'reason': type(exc).__name__}
    return summary


def _local_admission_busy(exc: Exception) -> bool:
    from ai_routing import LocalBusy

    return isinstance(exc, LocalBusy)


def _local_outage(exc: Exception) -> bool:
    from ai_routing import LocalUnavailable
    from operation_mode import news_only

    if _local_admission_busy(exc):
        return True

    return (news_only() and isinstance(exc, LocalUnavailable)
            and exc.local_failure_reason != 'local_context_capacity')


def _defer_rejected_article(rows, current, stamp):
    # Keep the existing global outage cooldown, but let a new story get the
    # next slot instead of repeatedly selecting a rejected source version.
    with get_db_connection() as conn:
        for row in rows:
            conn.execute("""UPDATE scanner_news_jobs
                SET next_attempt_at=?,last_error='local_completion_503_deferred',updated_at=?
                WHERE id=? AND status IN ('pending','retry') AND attempts=?
                AND EXISTS(SELECT 1 FROM scanner_news WHERE id=? AND content_hash=?)""",
                (_z(current + timedelta(minutes=30)), stamp, row['job_id'], row['attempts'],
                 row['id'], row['content_hash']))


def _default_analyzer(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from news_quality import analyze_one
    from news_evidence import review
    output = []
    for row in rows:
        try:
            output.append(review(row, analyze_one))
        except Exception as exc:
            if _local_outage(exc):
                output.append({'id': row['id'], '_local_outage': True,
                               '_admission_busy': _local_admission_busy(exc),
                               '_completion_503': getattr(exc, 'local_completion_503', False) is True})
                break
            # One malformed response must never poison every item in a batch.
            output.append({**getattr(exc, 'news_evidence_meta', {}), 'id': row['id'], '_error': type(exc).__name__ + ':' +
                           (str(exc) if str(exc).startswith(('news_', 'public_news_', 'openrouter_transport_failed:', 'provider_http_')) else __import__('retry_policy').detail(exc)),
                           '_retry_after':getattr(exc,'retry_after_seconds',0)})
    return output


def _notice_importance(message, row, *, report=False, analyst=False):
    from news_notice_importance import add_importance, news_importance
    from news_quality import source_facts
    from operation_mode import news_only

    facts = source_facts(row)
    importance = news_importance(facts['title'], facts['source_excerpt'], report=report, analyst=analyst)
    if news_only() and importance.startswith('חשיבות לא נקבעה ·'):
        return message
    return add_importance(message, importance)


def _compact_stock_notice(row, *, heading, personal=False):
    from news_copy import complementary_text
    from news_report_routing import is_company_report
    from news_quality import source_facts

    original = str(row.get('title') or '').strip()
    facts = source_facts(row)
    report = is_company_report(facts['title'], facts['source_excerpt'])
    title = original if report and original else str(row.get('title_he') or original or 'עדכון').strip()
    summary = row.get('summary_he')
    from operation_mode import news_only
    if news_only():
        from news_only_editorial import qualified_copy
        title, summary = qualified_copy(original, title, summary)
    summary = complementary_text(title, summary)
    if len(summary) > 550 and not report:
        summary = ''  # Keep the whole headline instead of clipping a qualifier.
    direction = {'positive': 'חיובית', 'negative': 'שלילית', 'mixed': 'מעורבת',
                 'neutral': 'ניטרלית'}.get(row.get('impact'))
    subject = f"סימול: {row['ticker']} · {heading}"
    from telegram_topics import stock_impact_enabled, with_stock_impact
    if direction and not stock_impact_enabled():
        subject += f' · השפעה אפשרית {direction}'
    lines = [subject, f'כותרת: {title}']
    if summary:
        lines.append(summary)
    if explanation := _public_news_explanation(row):
        lines.extend(('', explanation))
    elif row.get('headline_only'):
        lines.append('כותרת בלבד')
    elif personal and (interpretation := str(row.get('interpretation_he') or '').strip()):
        interpretation = re.sub(r'^פרשנות AI(?: זהירה)?:\s*', '', interpretation)
        interpretation = complementary_text(title, interpretation, summary)
        if 0 < len(interpretation) <= 220:
            lines.extend(('', f'פרשנות AI: {interpretation}'))
    lines.append(f"פורסם: {_publication_time_he(row['published_at'])}")
    return with_stock_impact(_notice_importance('\n'.join(lines), row), row.get('impact'))


def _news_alert_message(row: dict[str, Any]) -> str:
    return _compact_stock_notice(row, heading='חדשות לפוזיציה פתוחה', personal=True)


def _public_display_impact(row):
    from news_stock_display import display_impact
    from telegram_topics import stock_impact_enabled

    stored = row.get('impact')
    if not stock_impact_enabled():
        return stored
    return display_impact(row, {row.get('ticker')}, stored)


def _watchlist_alert_message(row: dict[str, Any]) -> str:
    from operation_mode import news_only
    if news_only():
        from news_only_editorial import qualified_copy, watchlist_parts
        from news_public_facts import enabled as require_public_facts, release_type
        original = str(row.get('title') or '')
        title, summary = qualified_copy(original, str(row.get('title_he') or original),
                                        row.get('summary_he'))
        headline_only = bool(row.get('headline_only')) and not (require_public_facts() and release_type(original))
        parts = watchlist_parts(row['ticker'], title, summary, headline_only=headline_only)
        if explanation := _public_news_explanation(row):
            parts.extend(('', explanation))
        from telegram_topics import with_stock_impact
        return with_stock_impact('\n'.join(parts), _public_display_impact(row))
    return _compact_stock_notice(row, heading='רשימת המעקב · ללא עסקה', personal=True)


def _stock_broadcast_alert_message(row: dict[str, Any]) -> str:
    from news_analyst_routing import enabled as analyst_enabled, is_analyst_update
    from news_report_routing import is_company_report
    from operation_mode import news_only
    facts = _loads(row.get('source_facts_json'), {})
    excerpt = facts.get('source_excerpt', '') if isinstance(facts, dict) else ''
    if (analyst_enabled() and is_analyst_update(row['title'], excerpt)
            and not is_company_report(row['title'], excerpt)
            and (row.get('title_he') or row.get('summary_he'))):
        from news_analyst_presentation import analyst_headline, compact_parts
        ticker = row['ticker']
        if news_only():
            from news_only_editorial import analyst_subject_symbol, qualified_copy
            ticker = analyst_subject_symbol(row['title'])
            title, summary = qualified_copy(row['title'], row.get('title_he') or row['title'],
                                            row.get('summary_he'))
        else:
            title, summary = row.get('title_he'), row.get('summary_he')
        if news_only():
            title = analyst_headline(row.get('title'), title)
        parts = compact_parts(title, summary, ticker)
        if not news_only():
            parts.append('פורסם: '+_publication_time_he(row['published_at']))
        from telegram_topics import with_stock_impact
        return with_stock_impact(_notice_importance('\n'.join(parts), row, analyst=True), _public_display_impact(row))
    if news_only() and not is_company_report(row['title'], excerpt):
        return _watchlist_alert_message(row)
    return _compact_stock_notice(row, heading='ידיעה שאינה סיגנל')


def _market_broadcast_alert_message(row: dict[str, Any]) -> str:
    impact = {"positive": "חיובית", "negative": "שלילית", "mixed": "מעורבת", "neutral": "ניטרלית", "unclear": "לא ברורה"}.get(row["impact"], row["impact"])
    message = "\n\n".join(("AI-Trader — חדשות שוק",
                         f"השפעה אפשרית: {impact}",
                         f"מידע מהמקור:\nכותרת: {row['title']}\nזמן פרסום: {_publication_time_he(row['published_at'])}",
                         f"תקציר בעברית שנוצר ב־AI:\n{row.get('summary_he') or 'לא נוצר תקציר.'}",
                         f"פרשנות AI:\n{row.get('interpretation_he') or 'קיימת אי־ודאות.'}",
                         f"מפרסם מקורי: {row.get('original_publisher') or row['publisher']}\nקישור ישיר: {row['url']}",
                         "עדכון שוק בלבד — לא נוצרו סיגנל או עסקה."))[:4000]
    return _notice_importance(message, row)


def _telegram_bulletin_text(text: str) -> str:
    """Remove relay branding, not journalistic attribution or factual clauses."""
    text = re.sub(r'(?:\s+\$MACRO)?\s*\|\s*FJ\b|\s+\$MACRO\s*$', '', text, flags=re.I)
    text = re.sub(r'(?:המידע|הדיווח|הידיעה)\s+(?:פורסם|פורסמה)\s+בערוץ\s+(?:Telegram|טלגרם)\s+@[A-Za-z0-9_]+\s*[.]?', '', text, flags=re.I)
    text = re.sub(r'(?<!\w)@[A-Za-z0-9_]+', '', text)
    text = re.sub(r'(?m)^\s*\(\s*\)\s*$', '', text)
    return re.sub(r'[ \t]{2,}', ' ', text).strip()


def _public_news_explanation(row):
    from news_copy import complementary_text
    from news_quality import PUBLIC_EDITORIAL_VERSION

    text = _telegram_bulletin_text(str(row.get('interpretation_he') or '')).strip()
    if row.get('quality_version') == PUBLIC_EDITORIAL_VERSION and 0 < len(text) <= 220:
        title, summary = (_telegram_bulletin_text(str(row.get(field) or ''))
                          for field in ('title_he', 'summary_he'))
        text = complementary_text(title, text, summary)
        if text and not re.search(
                r'^האם\s|[?？]$|(?:המקור (?:אינו|לא) מספק|אין מספיק (?:מידע|הקשר)|התרגום חסר)', text):
            return 'משמעות אפשרית (AI): ' + text
    return ''


def _publish_official_macro(cur, news_id, item, current, stamp):
    from news_official_macro import bulletin
    from news_public_importance import enabled as strict_quality
    from operation_mode import news_only

    if not news_only() or (item['provider'] != 'ecb' and not strict_quality()):
        return
    parts = bulletin(item, item.get("source_excerpt"))
    if not parts:
        return
    row = dict(cur.execute("SELECT * FROM scanner_news WHERE id=?", (news_id,)).fetchone())
    title, summary = parts
    result = {"title_he": title, "summary_he": summary, "_official_macro": True}
    if _queue_general_bulletin(cur, row, result, current, stamp, translation_only=True):
        cur.execute("""UPDATE scanner_news SET title_he=?,summary_he=?,analysis_status='public_translated',
                    analyzed_at=?,updated_at=? WHERE id=?""", (title, summary, stamp, stamp, news_id))
        cur.execute("UPDATE scanner_news_jobs SET status='done',updated_at=? WHERE news_id=?", (stamp, news_id))


def _queue_general_bulletin(cur, row, result, current, stamp, *, translation_only=False) -> bool:
    """General news is separate from trade-impact alerts; never replay old backlog."""
    if os.getenv("STOCK_SCANNER_GENERAL_NEWS_ENABLED", "true").lower() != "true":
        return False
    from news_public_importance import enabled as strict_public_quality, row_publication_check
    if not row_publication_check(row, event_type='market_news')[0]:return False
    title = str(result.get("title_he") or "").strip()
    from news_topic_materiality import proposed_status_preserved
    from operation_mode import news_only
    if strict_public_quality() and news_only() and not proposed_status_preserved(row.get("title"), title):
        return False
    age = (current - _parse_time(row["published_at"])).total_seconds()
    from news_catchup import active_catchup

    if (row.get("scope") != "market" or _loads(row.get("verified_tickers_json"), []) or
            row.get("provider") not in PROVIDERS or (not translation_only and result.get("related") is not True) or
            not re.search(r"[\u0590-\u05ff]", title) or
            not (0 <= age <= _int_env("STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS", 6, 1, 24) * 3600
                 or active_catchup(row, current))):
        return False
    if not translation_only:
        try:
            if strict_public_quality():
                import math
                raw_relevance=result.get('relevance')
                if (type(raw_relevance) not in (int,float) or not math.isfinite(raw_relevance)
                        or not 0<=raw_relevance<=1):return False
            if float(result.get("relevance", 0)) < max(_float_env("STOCK_SCANNER_GENERAL_NEWS_MIN_RELEVANCE", .3, .3, 1),.55 if strict_public_quality() else 0):
                return False
            if strict_public_quality() and result.get('materiality') not in ('medium','high'):return False
        except (TypeError, ValueError):
            return False
    release_bulletin = None
    from news_quality import unvetoed_public_flow
    if unvetoed_public_flow():
        from news_macro_release_groups import public_release, prepare
        from news_quality import source_facts
        release = public_release(row, source_facts(row))
        if release is not None:
            release_bulletin = prepare(cur, row, release, current)
            if release_bulletin is None:
                return False
    macro_figures = ()
    if strict_public_quality() and row.get("provider") == "telegram_channels":
        from news_macro_bulletins import releases, unpublished_figures
        facts = _loads(row.get("source_facts_json"), {})
        source_excerpt = facts.get("source_excerpt", "") if isinstance(facts, dict) else ""
        macro_figures = releases(row.get("title"), source_excerpt)
        if macro_figures:
            macro_figures = unpublished_figures(cur, row, macro_figures, _parse_time(row["published_at"]))
            if not macro_figures:
                return False
    if release_bulletin is None:
        from news_publication_gate import enabled as publication_gate_enabled

        version_filter = ((row.get('content_hash') or 'v1')
                          if publication_gate_enabled() and row.get('provider') != 'global_voices' else None)
        event_filter, values = _same_event_filter("seen", row, publication_version=version_filter)
        cur.execute(f"""SELECT 1 FROM scanner_news_broadcast_alerts a
            JOIN scanner_news seen ON seen.id=a.news_id
            WHERE a.channel='market' AND ({event_filter}) LIMIT 1""", tuple(values))
        if cur.fetchone():
            return False
    version = row.get("content_hash") or "v1"
    cur.execute("""INSERT INTO scanner_news_broadcast_alerts
        (news_id,channel,ticker,event_version,created_at) VALUES(?,'market','',?,?)
        ON CONFLICT(news_id,channel,ticker,event_version) DO NOTHING""", (row["id"], version, stamp))
    if not cur.rowcount:
        return False
    from news_copy import complementary_text

    if release_bulletin is not None:
        from news_macro_release_groups import COLLECT_FOR
        from scanner_engine import enqueue_telegram

        key = f"market-news:{row['id']}:{version}"
        queued = enqueue_telegram(cur, key, "market_news", release_bulletin, published_at=row["published_at"])
        if queued:
            cur.execute("UPDATE scanner_telegram_outbox SET next_attempt_at=? WHERE dedupe_key=? AND status='pending'",
                        (_z(current + COLLECT_FOR), key))
            import news_eurozone_cpi as euro_cpi

            if release.family == euro_cpi.FAMILY:
                return euro_cpi.coalesce(cur, row, key, current)
        return queued
    if result.get("_official_macro") is True:
        from scanner_engine import enqueue_telegram
        parts = (f"📰 {title}", complementary_text(title, result["summary_he"]))
        return enqueue_telegram(cur, f"market-news:{row['id']}:{version}", "market_news",
                                "\n".join(filter(None, parts)), published_at=row["published_at"])
    if macro_figures:
        from news_macro_bulletins import render
        from scanner_engine import enqueue_telegram
        from news_notice_importance import add_importance, macro_importance
        annotation = macro_importance((fact.values[0], fact.values[1]) for fact in macro_figures)
        message = add_importance(render(macro_figures), annotation, limit=3420) + f"\n\nפורסם: {_publication_time_he(row['published_at'])}"
        if explanation := _public_news_explanation(result):
            message += '\n\n' + explanation
        return enqueue_telegram(cur, f"market-news:{row['id']}:{version}", "market_news",
                                message, published_at=row["published_at"])
    # Keep source facts and trader-oriented interpretation visibly separate.
    summary = str(result.get("summary_he") or "").strip()
    interpretation = ("" if os.getenv("STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED", "false").lower() == "true"
                      else str(result.get("interpretation_he") or "").strip())
    telegram_post = row.get("source_kind") == "telegram_post"
    if telegram_post:
        title = _telegram_bulletin_text(title)
        summary = _telegram_bulletin_text(summary)
        interpretation = _telegram_bulletin_text(interpretation)
    from news_report_routing import is_company_report, REPORT_PREFIX, results_only_enabled
    source_facts = _loads(row.get('source_facts_json'), {})
    source_excerpt = source_facts.get('source_excerpt','') if isinstance(source_facts,dict) else ''
    source_report=is_company_report(row.get('title'),source_excerpt)
    shown_report=is_company_report(title,summary)
    report = source_report and shown_report if results_only_enabled() else source_report or shown_report
    from operation_mode import news_only
    if news_only():
        from news_only_editorial import qualified_copy
        title, summary = qualified_copy(row.get('title'), title, summary)
        interpretation = ''
    from news_analyst_routing import enabled as analyst_enabled, is_analyst_update
    compact_analyst = not report and analyst_enabled() and is_analyst_update(row.get('title'),source_excerpt)
    parts = [(REPORT_PREFIX if report else "📰 ") + title]
    summary = complementary_text(title, summary)
    from news_public_facts import enabled as require_public_facts, release_type
    if (telegram_post or not row.get("headline_only") or
            (require_public_facts() and source_excerpt and release_type(row.get('title')))) and summary:
        parts.append(summary)
    if compact_analyst:
        from news_analyst_presentation import analyst_headline, compact_parts
        from news_only_editorial import analyst_subject_symbol
        if news_only():
            title = analyst_headline(row.get('title'), title)
        parts = compact_parts(title,summary, analyst_subject_symbol(row.get('title')) if news_only() else '')
    interpretation = complementary_text(title, interpretation, summary)
    if interpretation and not compact_analyst and len(interpretation) <= 220:
        parts.append("משמעות אפשרית לסוחר (AI): " + interpretation)
    from news_macro_routing import is_macro_story

    if not (report or compact_analyst or is_macro_story(row)) and (explanation := _public_news_explanation(result)):
        parts.append(explanation)
    # General translation/source limitations live in the pinned topic notice.
    # Never remove attribution or uncertainty from the actual reported facts.
    if not news_only() and telegram_post:
        # Keep provenance in storage, but omit channel promotion from the bulletin.
        parts.append(f"פורסם: {_publication_time_he(row['published_at'])}")
    elif not news_only():
        parts.append(f"מקור: {row.get('original_publisher') or row['publisher']}\n"
                     f"פורסם: {_publication_time_he(row['published_at'])}\n{row['url']}")
    if row.get('provider') == 'global_voices':
        parts.insert(0, f"{row.get('original_publisher') or row['publisher']}\n{row['url']}")
        parts.append("CC BY 3.0 · כותרת בתרגום אוטומטי\nhttps://creativecommons.org/licenses/by/3.0/")
    message = _notice_importance("\n\n".join(parts), row, report=report, analyst=compact_analyst)
    from news_hourly_digest import queue_or_send

    key = f"market-news:{row['id']}:{version}"
    queued = queue_or_send(cur, row, key, "market_news", message, current, title=title, detail=summary)
    if (queued and translation_only and telegram_post and row.get('provider') == 'telegram_channels'
            and unvetoed_public_flow()):
        from news_swiss_forecast import coalesce

        return coalesce(cur, row, key, message, current)
    return queued


def _company_for_ticker(cur, ticker: str) -> str:
    queries = (
        "SELECT company FROM scanner_trades WHERE ticker=? AND company IS NOT NULL AND company!='' ORDER BY id DESC LIMIT 1",
        "SELECT company FROM scanner_signals WHERE ticker=? AND company IS NOT NULL AND company!='' ORDER BY id DESC LIMIT 1",
        "SELECT company FROM scanner_news_watchlist WHERE ticker=? AND company IS NOT NULL AND company!='' ORDER BY updated_at DESC LIMIT 1",
        "SELECT company FROM scanner_candidates WHERE ticker=? AND company IS NOT NULL AND company!='' ORDER BY id DESC LIMIT 1",
    )
    for query in queries:
        cur.execute(query, (ticker,))
        row = cur.fetchone()
        if row and row["company"]:
            return str(row["company"])
    return ticker


def _same_event_filter(alias: str, row: dict[str, Any], *, issuer_source_version=None,
                       publication_version=None) -> tuple[str, list[Any]]:
    """Match the same published event even when legacy ingestion made two rows."""
    clauses = [f"{alias}.id=?"]
    values: list[Any] = [row["id"]]
    if row.get("url"):
        clauses.append(f"{alias}.url=?")
        values.append(row["url"])
    if row.get("canonical_key"):
        clauses.append(f"{alias}.canonical_key=?")
        values.append(row["canonical_key"])
    if issuer_source_version and row.get("published_at"):
        # Share-class-specific canonical keys can represent identical facts
        # from the same day. Require the exact source content, not a fuzzy title.
        clauses.append(f"({alias}.content_hash=? AND SUBSTR({alias}.published_at,1,10)=?)")
        values.extend((issuer_source_version, row["published_at"][:10]))
    expression = " OR ".join(clauses)
    if version := row.get('_news_version') or publication_version:
        # The alert ledger, not the mutable source row, identifies the version
        # actually queued for this recipient/topic. A correction is not replay.
        expression = f"({expression}) AND a.event_version=?"
        values.append(version)
    return expression, values


def _queue_legacy_priority_news(cur, current: datetime, stamp: str) -> int:
    """Upgrade legacy translated rows after they gain a priority relationship.

    The older market-news translator records Hebrew text but does not evaluate
    materiality. If the priority provider later verifies the same item for a
    watchlist ticker/open position, the canonical row is reused. Queue that row
    once for the full news analyzer instead of silently leaving it translated.
    """
    cutoff = current - timedelta(hours=_int_env("STOCK_SCANNER_NEWS_FEED_MAX_AGE_HOURS", 168, 24, 720))
    cur.execute("""SELECT n.id,n.ticker,n.scope,n.signal_id,n.published_at,n.verified_tickers_json,n.analysis_status,
            w.enabled watch_enabled,w.created_at watch_created
        FROM scanner_news n LEFT JOIN scanner_news_watchlist w ON w.ticker=n.ticker
        WHERE n.analysis_status IN ('pending_translation','translated','public_translated')
          AND n.scope IN ('open_position','active_signal','watchlist','market','universe')
          AND (n.scope!='market' OR n.provider IS NOT NULL)
          AND (n.scope!='universe' OR COALESCE(n.verified_tickers_json,'') NOT IN ('','[]'))
          AND (n.scope!='market' OR n.analysis_status!='public_translated'
               OR COALESCE(n.verified_tickers_json,'') NOT IN ('','[]'))
          AND (n.scope!='watchlist' OR (w.enabled=1 AND w.created_at IS NOT NULL AND w.created_at!=''))""")
    queued = 0
    for row in cur.fetchall():
        published = _parse_time(row["published_at"])
        if published < cutoff:
            continue
        if row['analysis_status'] == 'public_translated' and row['scope']=='market' and not _loads(row['verified_tickers_json'], []):
            continue  # Do not schedule the same public translation repeatedly.
        if row['scope'] == 'universe':
            verified = _loads(row['verified_tickers_json'], [])
            boundary = os.getenv('TELEGRAM_NEWS_NOT_BEFORE', '').strip()
            if (not verified or published < current - timedelta(hours=feed_settings()['scan_bridge_max_age'])
                    or (boundary and published < _parse_time(boundary))):
                continue
        elif row["scope"] == "market":
            if (os.getenv("STOCK_SCANNER_GENERAL_NEWS_ENABLED", "true").lower() != "true" or
                    published < current - timedelta(hours=_int_env("STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS", 6, 1, 24))):
                continue
        elif row["scope"] == "watchlist":
            verified = {str(value).upper() for value in _loads(row["verified_tickers_json"], [])}
            ticker = str(row["ticker"] or "").upper()
            if (not row["watch_enabled"] or not row["watch_created"] or
                    published < _parse_time(row["watch_created"]) or (verified and ticker not in verified)):
                continue
        elif row["scope"] == "open_position":
            cur.execute("""SELECT 1 FROM scanner_trade_news l JOIN scanner_trades t ON t.id=l.trade_id
                WHERE l.news_id=? AND t.status='open' AND t.is_shadow=0 LIMIT 1""", (row["id"],))
            if not cur.fetchone():
                continue
        elif row["scope"] == "active_signal":
            cur.execute("""SELECT 1 FROM scanner_signals WHERE id=?
                AND status IN ('ACTIVE','PENDING_ENTRY','ENTERED') LIMIT 1""", (row["signal_id"],))
            if not cur.fetchone():
                continue
        priority = 100 if row["scope"] == "open_position" else 80 if row["scope"] == "watchlist" else 30 if row["scope"] == "market" else 40 if row['scope'] == 'universe' else 70
        cur.execute("UPDATE scanner_news SET analysis_status='pending_analysis',analysis_error=NULL,updated_at=? WHERE id=?",
                    (stamp, row["id"]))
        cur.execute("SELECT id FROM scanner_news_jobs WHERE news_id=?", (row["id"],))
        job = cur.fetchone()
        if job:
            cur.execute("""UPDATE scanner_news_jobs SET priority=?,status='pending',attempts=0,
                next_attempt_at=?,last_error=NULL,updated_at=? WHERE news_id=?""",
                        (priority, stamp, stamp, row["id"]))
        else:
            cur.execute("""INSERT INTO scanner_news_jobs(news_id,priority,status,next_attempt_at,created_at,updated_at)
                VALUES(?,?,'pending',?,?,?)""", (row["id"], priority, stamp, stamp, stamp))
        queued += 1
    return queued


def analyze_news_jobs(limit: int | None = None, analyzer: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
                      at: datetime | None = None) -> dict[str, Any]:
    # The six-hour review and continuous feed share this queue. Do not analyze
    # the same story concurrently or compare duplicates before the first commits.
    if not NEWS_ANALYSIS_LOCK.acquire(blocking=False):
        return {'analyzed': 0, 'alerts': 0, 'errors': [], 'busy': True}
    story_token = None
    try:
        if analyzer is None:
            from ai_routing import enabled, openrouter_fallback_enabled
            from news_local_backoff import remaining
            delay = remaining() if enabled() and not openrouter_fallback_enabled() else 0
            if delay > 0:
                # No job claim, attempt increment, source mutation or publication.
                return {'analyzed': 0, 'alerts': 0, 'errors': [],
                        'deferred': True, 'retry_after_seconds': delay}
            from news_local_backoff import begin_story
            story_token = begin_story()
        from news_events.control import active
        if active():
            from news_events.runtime import analyze_jobs
            outcome = analyze_jobs(at)
        else:
            outcome = _analyze_news_jobs(limit, analyzer, at)
        if analyzer is None:
            from news_local_backoff import story_completed, story_incomplete
            if outcome.get('analyzed',0)>0 and not outcome.get('errors'):
                story_completed()
            else:
                story_incomplete()
        return outcome
    except Exception:
        if analyzer is None:
            from news_local_backoff import story_incomplete
            story_incomplete()
        raise
    finally:
        if story_token is not None:
            from news_local_backoff import end_story
            end_story(story_token)
        NEWS_ANALYSIS_LOCK.release()


def _expire_public_news_jobs(cur, stamp, cutoff, day_start, *, public_only=False):
    """Retire a bounded historical batch without deleting its source records."""
    from news_catchup import CATCHUP_VERSION

    scope = """AND n.scope IN ('market','universe','watchlist') AND n.signal_id IS NULL
        AND NOT EXISTS(SELECT 1 FROM scanner_trade_news WHERE news_id=n.id)""" if public_only else ''
    rows = cur.execute(f"""SELECT j.id job_id,n.id news_id FROM scanner_news_jobs j
        JOIN scanner_news n ON n.id=j.news_id
        WHERE j.status IN ('pending','retry') {scope} AND n.published_at<?
          AND (COALESCE(n.quality_version,0)<>? OR n.published_at<?)
        ORDER BY n.published_at,j.id LIMIT 250""", (cutoff, CATCHUP_VERSION, day_start)).fetchall()
    if not rows:
        return
    slots = ','.join('?' for _ in rows)
    cur.execute(f"UPDATE scanner_news_jobs SET status='stale_skipped',last_error='stale_content',updated_at=? WHERE id IN ({slots})",
                (stamp, *(row['job_id'] for row in rows)))
    cur.execute(f"UPDATE scanner_news SET analysis_status='stale_skipped',updated_at=? WHERE id IN ({slots})",
                (stamp, *(row['news_id'] for row in rows)))


def _retire_market_jobs_without_publishing_evidence(cur, stamp, cutoff):
    """Check the same source facts used by publication before spending model time."""
    from news_public_importance import enabled, row_publication_check
    from news_quality import public_translation_only
    from news_report_routing import is_company_report

    if not enabled() or os.getenv('STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED', 'false').lower() != 'true':
        return
    rows = cur.execute("""SELECT n.*,j.id job_id FROM scanner_news_jobs j
        JOIN scanner_news n ON n.id=j.news_id
        WHERE j.status IN ('pending','retry') AND j.next_attempt_at<=?
          AND n.scope='market' AND n.ticker IS NULL AND n.signal_id IS NULL
          AND (n.verified_tickers_json IS NULL OR n.verified_tickers_json IN ('','[]'))
          AND n.published_at>=? AND (n.quality_version IS NULL OR n.quality_version<>-2)
        ORDER BY n.published_at DESC,j.id LIMIT 80""", (stamp, cutoff)).fetchall()
    for record in rows:
        row = dict(record)
        if not public_translation_only(row):
            continue
        facts = _loads(row.get('source_facts_json'), {})
        if is_company_report(row['title'], facts.get('source_excerpt', '') if isinstance(facts, dict) else ''):
            continue
        allowed, reason = row_publication_check(row, event_type='market_news')
        if not allowed:
            cur.execute("UPDATE scanner_news_jobs SET status='done',last_error=?,updated_at=? WHERE id=?",
                        (reason, stamp, row['job_id']))
            cur.execute("UPDATE scanner_news SET analysis_status='irrelevant',updated_at=? WHERE id=?",
                        (stamp, row['id']))


def _skip_confirmed_market_copies(rows, current, stamp):
    from news_publication_gate import enabled
    from news_quality import public_translation_only

    if not enabled() or not any(public_translation_only(row) for row in rows):
        return rows
    retained = []
    with get_db_connection() as conn:
        cur = conn.cursor()
        _begin_news_ingestion(cur)
        for row in rows:
            if not _retire_exact_copy(cur, row, current, stamp):
                retained.append(row)
    return retained


def _retire_exact_copy(cur, row, current, stamp, confirmed=None):
    from news_publication_receipts import already_sent_exact_market_source
    from news_quality import public_translation_only

    if (not public_translation_only(row) or (row.get('quality_version') or 0) < 0
            or row.get('provider') in {None, 'global_voices', 'sec_edgar'}
            or not already_sent_exact_market_source(cur, row, current, confirmed=confirmed)):
        return False
    cur.execute("""UPDATE scanner_news_jobs SET status='done',last_error='public_news_exact_sent_before_model',
        updated_at=? WHERE id=? AND status IN ('pending','retry') AND attempts=?
        AND EXISTS(SELECT 1 FROM scanner_news WHERE id=? AND content_hash=? AND scope='market'
            AND ticker IS NULL AND signal_id IS NULL
            AND COALESCE(verified_tickers_json,'[]') IN ('[]',''))""",
        (stamp, row['job_id'], row['attempts'], row['id'], row.get('content_hash')))
    if cur.rowcount:
        cur.execute("UPDATE scanner_news SET analysis_status='duplicate_event',updated_at=? WHERE id=?",
                    (stamp, row['id']))
        return True
    return False


def _screen_public_queue(cur, rows, stamp):
    """Avoid inference only when the existing source policy proves no public route."""
    from news_evidence import audit
    from news_public_facts import source_reason
    from news_public_noise import public_noise_reason
    from news_publication_gate import publication_decision
    from news_quality import PUBLIC_EDITORIAL_VERSION, public_editorial_flow

    watched = {row['ticker'] for row in cur.execute(
        'SELECT ticker FROM scanner_news_watchlist WHERE enabled=1')}
    terminal_reasons = {'public_quality_opinion_or_promotion', 'public_quality_preview_or_recap'}
    remaining = []
    for row in rows:
        reason = None
        if (public_editorial_flow(row) and row.get('quality_version') != -2 and not source_reason(row)
                and not cur.execute('SELECT 1 FROM scanner_trade_news WHERE news_id=? LIMIT 1', (row['id'],)).fetchone()):
            reason = public_noise_reason(row)
            if not reason and row['scope'] == 'universe':
                tickers = _loads(row['verified_tickers_json'], [])
                if (isinstance(tickers, list) and tickers and all(isinstance(ticker, str) for ticker in tickers)
                        and not any(watched.intersection(watchlist_issuer_tickers(ticker, title=row['title']))
                                    for ticker in tickers)):
                    verdict = publication_decision(cur, {**row, 'quality_version': PUBLIC_EDITORIAL_VERSION},
                                                   'stock_news', tickers)
                    if verdict and verdict.disposition == 'hold' and verdict.reason in terminal_reasons:
                        reason = f'publication_gate_hold:{verdict.reason}'
        if not reason:
            remaining.append(row)
            continue
        cur.execute("UPDATE scanner_news_jobs SET status='done',last_error=?,updated_at=? WHERE id=?",
                    (reason, stamp, row['job_id']))
        cur.execute("UPDATE scanner_news SET analysis_status='rejected',analysis_error=NULL,updated_at=? WHERE id=?",
                    (stamp, row['id']))
        audit(cur, row, {}, reason=reason, at=stamp)
    return remaining


def _screen_pending_public_backlog(cur, stamp, public_cutoff, catchup_start, *, copies_at=None):
    """Sweep a rotating page independent of inference priority."""
    from news_catchup import CATCHUP_VERSION

    rows = [dict(row) for row in cur.execute("""SELECT n.*,j.id job_id,j.attempts
        FROM scanner_news_jobs j JOIN scanner_news n ON n.id=j.news_id
        WHERE j.id>? AND j.status IN ('pending','retry') AND j.next_attempt_at<=?
          AND n.scope IN ('market','universe','watchlist') AND n.signal_id IS NULL
          AND (n.published_at>=? OR (n.quality_version=? AND n.published_at>=?))
        ORDER BY j.id LIMIT ?""", (_public_queue_after_job, stamp, public_cutoff,
                                 CATCHUP_VERSION, catchup_start, _PUBLIC_QUEUE_SCAN_LIMIT))]
    kept = _screen_public_queue(cur, rows, stamp) if rows else []
    if copies_at:
        # Avoid re-reading a potentially large receipt history for each item.
        from news_publication_receipts import history
        confirmed = None
        for row in kept:
            if (row['scope'] == 'market' and not row.get('ticker')
                    and row.get('verified_tickers_json') in (None, '[]', '')
                    and not cur.execute('SELECT 1 FROM scanner_trade_news WHERE news_id=? LIMIT 1', (row['id'],)).fetchone()):
                if confirmed is None:
                    confirmed = history(cur, copies_at)
                _retire_exact_copy(cur, row, copies_at, stamp, confirmed)
    next_job = rows[-1]['job_id'] if len(rows) == _PUBLIC_QUEUE_SCAN_LIMIT else 0
    return len(rows) - len(kept), next_job


def maintain_offline_queue(at=None):
    """Run on the feed clock. Never claim a job, contact AI or release an item."""
    global _public_queue_after_job
    from ai_routing import enabled, openrouter_fallback_enabled
    from news_catchup import day_start
    from news_events.control import active
    from news_local_backoff import remaining
    from news_publication_gate import enabled as gated
    from operation_mode import news_only

    if not (news_only() and gated() and enabled() and not openrouter_fallback_enabled()
            and remaining() > 0 and not active() and NEWS_ANALYSIS_LOCK.acquire(blocking=False)):
        return
    try:
        current = _now(at)
        stamp = _z(current)
        cutoff = _z(current - timedelta(hours=_int_env("STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS", 6, 1, 24)))
        start = _z(day_start(current))
        with get_db_connection() as conn:
            cur = conn.cursor()
            _begin_news_ingestion(cur)
            _expire_public_news_jobs(cur, stamp, cutoff, start, public_only=True)
            _, next_job = _screen_pending_public_backlog(cur, stamp, cutoff, start, copies_at=current)
            conn.commit()
            _public_queue_after_job = next_job
    finally:
        NEWS_ANALYSIS_LOCK.release()


def _prefer_fresh_public(cur, rows, fresh_cutoff, catchup_slot):
    """Rerank only the bounded public shortlist. Preserve the reserved older slot."""
    from news_publication_gate import decide

    if catchup_slot or len(rows) < 2 or any(
            row.get('signal_id') or row.get('thesis') or row['scope'] not in {'market', 'watchlist', 'universe'}
            for row in rows):
        return rows

    watched = [(r['ticker'], r['company']) for r in cur.execute(
        'SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1')] if any(
            r['scope'] == 'watchlist' for r in rows) else []

    def rank(row):
        topic = {'market': 'market_news', 'watchlist': 'watchlist_news', 'universe': 'stock_news'}.get(row['scope'])
        if not topic:
            return 0
        verdict = decide(row, topic, watched=watched)
        fresh = 5 if row['published_at'] >= fresh_cutoff else 0
        score = {'direct': 3, 'specialist': 3, 'digest': 2}.get(verdict.disposition, 1)
        return fresh + score + int(score > 1 and topic == 'watchlist_news')

    return sorted(rows, key=rank, reverse=True)


def _reviewed_job_current(cur, row):
    current_job = cur.execute("""SELECT n.content_hash,n.published_at,j.status,j.attempts
        FROM scanner_news n JOIN scanner_news_jobs j ON j.news_id=n.id
        WHERE n.id=? AND j.id=?""", (row['id'], row['job_id'])).fetchone()
    return (current_job is not None and current_job['status'] in {'pending', 'retry'}
            and all(current_job[key] == row[key] for key in ('content_hash', 'published_at', 'attempts')))


def _analyze_news_jobs(limit=None, analyzer=None, at=None):
    global _public_queue_after_job
    current, stamp = _now(at), _z(at)
    limit = limit or feed_settings()["analysis_batch"]
    if analyzer is None:
        # Commit each story before reviewing the next, including duplicate
        # comparison. A long multi-item generation cannot starve fresh news.
        limit = 1
    conn = get_db_connection(); cur = conn.cursor()
    from news_catchup import CATCHUP_VERSION, day_start
    from news_publication_gate import enabled as publication_gate_enabled
    from operation_mode import news_only

    public_cutoff = _z(current - timedelta(
        hours=_int_env("STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS", 6, 1, 24))) if news_only() else ''
    if public_cutoff:
        _begin_news_ingestion(cur)
    _queue_legacy_priority_news(cur, current, stamp)
    if public_cutoff:
        catchup_start = _z(day_start(current))
        _expire_public_news_jobs(cur, stamp, public_cutoff, catchup_start)
        _retire_market_jobs_without_publishing_evidence(cur, stamp, public_cutoff)
    else:
        catchup_start = stamp
    prioritize_bids = bool(public_cutoff and publication_gate_enabled())
    screen = prioritize_bids and analyzer is None
    screened = 0
    if screen:
        screened, next_job = _screen_pending_public_backlog(cur, stamp, public_cutoff, catchup_start)
    if not screen:
        conn.commit()
    cur.execute("SELECT COUNT(*) n FROM scanner_news_jobs WHERE status='done'")
    catchup_slot = int(cur.fetchone()['n']) % 5 == 4
    fresh_cutoff = (current - timedelta(minutes=10)).isoformat().replace('+00:00','Z')
    cur.execute("""SELECT n.*,j.id job_id,j.attempts,
        (SELECT s.reason FROM scanner_trade_news l JOIN scanner_trades t ON t.id=l.trade_id
         JOIN scanner_signals s ON s.id=t.signal_id
         WHERE l.news_id=n.id AND t.status='open' AND t.is_shadow=0 ORDER BY t.id LIMIT 1) thesis
        FROM scanner_news_jobs j JOIN scanner_news n ON n.id=j.news_id
        WHERE j.status IN ('pending','retry') AND j.next_attempt_at<=?
          AND (n.published_at>=? OR (n.quality_version=? AND n.published_at>=?))
        ORDER BY (CASE WHEN n.scope='market' THEN 90 ELSE j.priority END
          + MIN(30, MAX(0, (julianday(?) - julianday(j.created_at))*1440))
          + CASE WHEN (n.scope='market' OR (? AND n.scope IN ('watchlist','universe'))) AND n.published_at>=? THEN 100 ELSE 0 END
          + CASE WHEN ? AND j.created_at<? THEN 300 ELSE 0 END) DESC,
          j.id LIMIT ?""", (stamp, public_cutoff, CATCHUP_VERSION, catchup_start, stamp,
                            screen, fresh_cutoff, catchup_slot, fresh_cutoff, max(24, limit) if prioritize_bids else limit))
    rows = [dict(row) for row in cur.fetchall()]
    if screen:
        kept = _screen_public_queue(cur, rows, stamp)
        screened += len(rows) - len(kept)
        rows = _prefer_fresh_public(cur, kept, fresh_cutoff, catchup_slot)
        conn.commit()
        _public_queue_after_job = next_job
    if prioritize_bids:
        from news_bid_headlines import prefer_joint
        from news_target_pairs import prefer_note
        rows = prefer_note(prefer_joint(rows))[:limit]
    conn.close()
    if not rows:
        if screened:
            return {'analyzed': 0, 'alerts': 0, 'errors': [], 'source_screened': screened}
        from scanner_engine import set_service_status
        conn = get_db_connection()
        outstanding = conn.execute("SELECT COUNT(*) n FROM scanner_news_jobs WHERE status='retry'").fetchone()['n']
        conn.close()
        set_service_status("news_ai", "backoff" if outstanding else "idle",
                           f"Unresolved analysis jobs: {outstanding}" if outstanding else "No new due analysis jobs",
                           success=False)
        return {"analyzed": 0, "alerts": 0, "errors": []}
    from news_events.control import state as news_control
    fence=news_control().get('not_before')
    stale_ids = [row["id"] for row in rows if (fence and _parse_time(row['published_at']) < _parse_time(fence)) or _parse_time(row["published_at"]) <
                 current - timedelta(hours=_int_env("STOCK_SCANNER_NEWS_FEED_MAX_AGE_HOURS", 168, 24, 720))]
    if stale_ids:
        conn = get_db_connection(); cur = conn.cursor()
        for news_id in stale_ids:
            cur.execute("UPDATE scanner_news_jobs SET status='stale_skipped',updated_at=? WHERE news_id=?", (stamp, news_id))
            cur.execute("UPDATE scanner_news SET analysis_status='stale_skipped',updated_at=? WHERE id=?",
                        (stamp, news_id))
        conn.commit(); conn.close()
        rows = [row for row in rows if row["id"] not in stale_ids]
        if not rows:
            return {"analyzed": 0, "alerts": 0, "errors": []}
    if public_cutoff:
        from news_public_noise import ownership_filing_stub

        excluded = [row for row in rows if ownership_filing_stub(row)]
        if excluded:
            with get_db_connection() as conn:
                for row in excluded:
                    conn.execute("UPDATE scanner_news_jobs SET status='done',last_error=?,updated_at=? WHERE id=?",
                                 ('public_news_sec_ownership_metadata', stamp, row['job_id']))
                    conn.execute("UPDATE scanner_news SET analysis_status='irrelevant',updated_at=? WHERE id=?",
                                 (stamp, row['id']))
            excluded_ids = {row['id'] for row in excluded}
            rows = [row for row in rows if row['id'] not in excluded_ids]
        if not rows:
            return {"analyzed": 0, "alerts": 0, "errors": []}
    from news_public_facts import enabled as require_public_facts
    if require_public_facts():
        rows = [ready for row in rows
                if (ready := _ready_public_release(row, current, stamp)) is not None]
        if not rows:
            return {"analyzed": 0, "alerts": 0, "errors": []}
    if public_cutoff:
        rows = _skip_confirmed_market_copies(rows, current, stamp)
        if not rows:
            return {"analyzed": 0, "alerts": 0, "errors": []}
    try:
        results = (analyzer or _default_analyzer)(rows)
    except Exception as exc:
        if _local_admission_busy(exc):
            return _defer_news_for_local_admission()
        if _local_outage(exc):
            if getattr(exc, 'local_completion_503', False) is True:
                _defer_rejected_article(rows[:1], current, stamp)
            return _defer_news_for_local_outage()
        affected = 0
        with get_db_connection() as conn:
            cur = conn.cursor()
            _begin_news_ingestion(cur)
            for row in rows:
                if not _reviewed_job_current(cur, row):
                    continue
                attempts = int(row["attempts"]) + 1
                due = _z(current + timedelta(seconds=min(3600, 30 * (2 ** min(attempts, 7)))))
                state = 'failed' if attempts >= _int_env('STOCK_SCANNER_NEWS_ANALYSIS_MAX_ATTEMPTS', 6, 1, 20) else 'retry'
                cur.execute("UPDATE scanner_news_jobs SET status=?,attempts=?,next_attempt_at=?,last_error=?,updated_at=? WHERE id=?",
                            (state, attempts, due, type(exc).__name__, stamp, row["job_id"]))
                cur.execute("UPDATE scanner_news SET analysis_status='analysis_error',analysis_error=?,updated_at=? WHERE id=?",
                            (type(exc).__name__, stamp, row["id"]))
                affected += 1
        if not affected:
            return {"analyzed": 0, "alerts": 0, "errors": []}
        from scanner_engine import set_service_status
        set_service_status("news_ai", "error", type(exc).__name__)
        return {"analyzed": 0, "alerts": 0, "errors": [type(exc).__name__]}
    outage = any(isinstance(result, dict) and result.get('_local_outage') is True for result in results)
    if outage:
        rejected = {result['id'] for result in results if isinstance(result, dict)
                    and result.get('_local_outage') is True and result.get('_completion_503') is True}
        if rejected:
            _defer_rejected_article([row for row in rows if row['id'] in rejected], current, stamp)
        # Preserve both the interrupted article and any remaining jobs in this
        # batch. Durable analysis stages already saved by the reviewer survive.
        completed = {result['id'] for result in results if isinstance(result, dict)
                     and 'id' in result and not result.get('_local_outage')}
        rows = [row for row in rows if row['id'] in completed]
    if outage:
        deferred = (_defer_news_for_local_admission
                    if any(result.get('_admission_busy') for result in results if isinstance(result, dict))
                    else _defer_news_for_local_outage)
        if not rows:
            return deferred()
    with get_db_connection() as conn:
        cur = conn.cursor()
        _begin_news_ingestion(cur)
        analyzed, alerts, errors = _persist_news_analysis(cur, rows, results, current, stamp, at)
    if outage:
        return deferred(analyzed, alerts, errors)
    from scanner_engine import set_service_status
    conn = get_db_connection()
    unresolved = conn.execute("SELECT COUNT(*) n FROM scanner_news_jobs WHERE status='retry'").fetchone()['n']
    conn.close()
    set_service_status("news_ai", ("degraded" if analyzed else "error") if unresolved else "ok",
                       f"analyzed={analyzed} alerts_queued={alerts} unresolved={unresolved}", success=analyzed > 0)
    return {"analyzed": analyzed, "alerts": alerts, "errors": errors}


def _ready_public_release(row, current, stamp):
    from news_public_facts import exact_document_excerpt, source_reason

    if not (reason := source_reason(row)):
        return row
    with get_db_connection() as conn:
        cur = conn.cursor()
        _begin_news_ingestion(cur)
        sources = cur.execute("""SELECT url,published_at,provider,source_kind,raw_metadata_json
            FROM scanner_news_sources WHERE news_id=? ORDER BY id LIMIT 17""", (row['id'],)).fetchall()
        excerpt = exact_document_excerpt(row, sources) if len(sources) < 17 else ''
        if excerpt:
            facts = _loads(row.get('source_facts_json'), {})
            encoded = _json(_with_report_findings({**facts, 'title': row['title'], 'source_excerpt': excerpt,
                                                  'excerpt_from_retained_release': True}))
            revised = {**row, 'source_facts_json': encoded,
                       'content_hash': _sha(f"retained-release|{row['content_hash'] or ''}|{excerpt}")[:20]}
            if not source_reason(revised):
                cur.execute("""UPDATE scanner_news SET source_facts_json=?, content_hash=?, updated_at=?
                    WHERE id=? AND COALESCE(content_hash,'')=? AND EXISTS (SELECT 1
                    FROM scanner_news_jobs WHERE id=? AND status IN ('pending','retry') AND attempts=?)""",
                    (encoded, revised['content_hash'], stamp, row['id'], row['content_hash'] or '',
                     row['job_id'], row['attempts']))
                return revised if cur.rowcount else None
        retry_at = _z(current + timedelta(minutes=15))
        cur.execute("""UPDATE scanner_news_jobs SET status='retry',next_attempt_at=?,last_error=?,updated_at=?
            WHERE id=? AND status IN ('pending','retry') AND attempts=? AND EXISTS(
                SELECT 1 FROM scanner_news WHERE id=? AND COALESCE(content_hash,'')=?)""",
            (retry_at, reason, stamp, row['job_id'], row['attempts'], row['id'], row['content_hash'] or ''))
    return None


def _defer_news_for_local_admission(analyzed=0, alerts=0, errors=()):
    return dict(analyzed=analyzed, alerts=alerts, errors=list(errors), deferred=True)


def _defer_news_for_local_outage(analyzed=0, alerts=0, errors=()):
    from news_local_backoff import failed, remaining
    from scanner_engine import set_service_status

    # Reuse the news-only cooldown after a failed readiness or transport
    # check. Waiting for the PC does not consume an article's retry budget.
    if not remaining():
        failed()
    set_service_status("news_ai", "backoff", "Waiting for local inference", success=False)
    return {"analyzed": analyzed, "alerts": alerts, "errors": list(errors),
            "deferred": True, "retry_after_seconds": remaining()}


def _persist_news_analysis(cur, rows, results, current, stamp, at):
    """Commit only the article version the analyzer actually reviewed."""
    by_id = {int(item.get("id")): item for item in results if isinstance(item, dict) and str(item.get("id", "")).isdigit()}
    analyzed = alerts = 0
    errors = []
    from scanner_engine import enqueue_telegram
    from news_evidence import audit, needs_personal_route, publication_outcome, publication_allowed
    from news_public_noise import public_noise_reason
    from news_hourly_digest import queue_or_send
    from news_quality import PUBLIC_EDITORIAL_VERSION, unvetoed_public_flow
    from news_public_facts import enabled as require_public_facts, message_reason
    from news_publication_gate import covers_general_stock, enabled as publication_gate_enabled
    news_editorial = unvetoed_public_flow()
    publication_gate = publication_gate_enabled()
    for row in rows:
        if not _reviewed_job_current(cur, row):
            continue
        alerts_before = alerts
        source_version = row.get("content_hash")
        result = by_id.get(int(row["id"]))
        if require_public_facts() and result and not result.get('_error'):
            draft = '\n'.join(str(result.get(k) or '') for k in ('title_he', 'summary_he'))
            if reason := message_reason(row, draft):
                result = {'_error': reason}
        if result and result.get('_news_version'):
            # Local overlay only: never modify final-review source tables.
            row = {**row, '_news_version': result['_news_version'], 'content_hash': result['_news_version']}
        if result and not result.get('_public_translation_only'):
            audit(cur, row, result, at=stamp)
        if result and result.get('_error'):
            attempts = int(row['attempts']) + 1
            error = result['_error'][:1500]
            errors.append(error)
            state = 'failed' if attempts >= _int_env('STOCK_SCANNER_NEWS_ANALYSIS_MAX_ATTEMPTS', 6, 1, 20) else 'retry'
            if any(reason in error for reason in ('news_quality_rejected','news_missing_hebrew')):
                state='quality_rejected'
            if error.startswith('news_evidence_unavailable'):
                state = 'insufficient_information'
            audit(cur, row, result, reason='quality_failure' if state=='quality_rejected' else
                  'insufficient_information' if error.startswith('news_evidence_') else 'analysis_failure', at=stamp)
            due = _z(current + timedelta(seconds=max(min(3600, 30 * 2 ** min(attempts, 7)),float(result.get('_retry_after') or 0))))
            cur.execute("UPDATE scanner_news_jobs SET status=?,attempts=?,next_attempt_at=?,last_error=?,updated_at=? WHERE id=?",
                        (state, attempts, due, error, stamp, row['job_id']))
            cur.execute("UPDATE scanner_news SET analysis_status=?,analysis_error=?,updated_at=? WHERE id=?",
                        (state if state in ('quality_rejected','insufficient_information') else 'analysis_error',error, stamp, row['id']))
            continue
        if not result:
            state = 'failed' if int(row['attempts']) + 1 >= _int_env('STOCK_SCANNER_NEWS_ANALYSIS_MAX_ATTEMPTS', 6, 1, 20) else 'retry'
            errors.append('missing_result')
            cur.execute("UPDATE scanner_news_jobs SET status=?,attempts=attempts+1,next_attempt_at=?,last_error='missing_result',updated_at=? WHERE id=?",
                        (state, _z(current + timedelta(minutes=5)), stamp, row["job_id"]))
            cur.execute("UPDATE scanner_news SET analysis_status='analysis_error',analysis_error='missing_result' WHERE id=?", (row['id'],))
            continue
        uses_public_editorial = news_editorial and result.get('quality_version') == PUBLIC_EDITORIAL_VERSION
        if result.get('_public_translation_only'):
            # Revalidate scope in the write transaction: an item that gained a
            # ticker, position or signal must go through the trading analyzer.
            from database import using_postgres
            lock=' FOR UPDATE' if using_postgres() else ''
            current_row=cur.execute('''SELECT scope,ticker,signal_id,verified_tickers_json
                FROM scanner_news WHERE id=?'''+lock,(row['id'],)).fetchone()
            from news_quality import public_translation_only
            if not current_row or not public_translation_only(dict(current_row)):
                cur.execute("UPDATE scanner_news_jobs SET status='retry',next_attempt_at=?,updated_at=? WHERE id=?",
                            (stamp,stamp,row['job_id']))
                cur.execute("UPDATE scanner_news SET analysis_status='pending_analysis',updated_at=? WHERE id=?",(stamp,row['id']))
                errors.append('public_translation_scope_changed')
                continue
            duplicate=bool(result.get('duplicate_of'))
            cur.execute('''UPDATE scanner_news SET title_he=?,summary_he=?,sentiment=NULL,relevance=NULL,
                impact=NULL,materiality=NULL,thesis_effect=NULL,interpretation_he=?, quality_version=?,analysis_status=?,
                analyzed_at=?,analysis_error=NULL,duplicate_of=?,updated_at=? WHERE id=?''',
                (str(result['title_he'])[:500],str(result['summary_he'])[:1000],
                 result.get('interpretation_he') or None, result.get('quality_version', row.get('quality_version')),
                 'duplicate_event' if duplicate else 'public_translated',stamp,
                 result.get('duplicate_of') or None,stamp,row['id']))
            cur.execute("UPDATE scanner_news_jobs SET status='done',attempts=attempts+1,last_error=NULL,updated_at=? WHERE id=?",(stamp,row['job_id']))
            analyzed+=1
            if duplicate:
                audit(cur,row,result,reason='duplicate',at=stamp)
            elif not publication_allowed(row):
                audit(cur,row,result,reason='backlog_blocked',at=stamp)
            elif uses_public_editorial and (reason := public_noise_reason(row)):
                cur.execute("UPDATE scanner_news_jobs SET last_error=? WHERE id=?", (reason, row['job_id']))
                audit(cur,row,result,reason=reason,at=stamp)
            elif row.get('quality_version') != -2:
                queued=_queue_general_bulletin(cur,row,result,current,stamp,translation_only=True)
                alerts+=int(queued)
                if queued:
                    publication_outcome(cur,row,result,True,stamp)
                else:
                    from news_public_importance import row_publication_check
                    audit(cur,row,result,reason=row_publication_check(row, event_type='market_news')[1] or 'translation_not_queued',at=stamp)
            continue
        sentiment = result.get("sentiment") if result.get("sentiment") in {"positive", "negative", "mixed", "neutral", "unclear"} else "unclear"
        materiality = result.get("materiality") if result.get("materiality") in {"low", "medium", "high"} else "low"
        thesis_effect = result.get("thesis_effect") if result.get("thesis_effect") in {"supports", "weakens", "unchanged"} else "unchanged"
        related = bool(result.get("related"))
        unvetoed = uses_public_editorial and row.get('scope') in {'watchlist', 'universe'}
        if unvetoed:
            materiality = None  # The explanation-only path never measured importance.
            if result.get('_impact_review'):
                row = {**row, '_impact_review': result['_impact_review']}
        relevance = None
        if not unvetoed:
            try:
                relevance = max(0.0, min(1.0, float(result.get("relevance", 0))))
            except (TypeError, ValueError):
                relevance = 0.0
        title_he = str(result.get("title_he") or result.get("summary_he") or "")[:500]
        cur.execute("""UPDATE scanner_news SET title_he=?,summary_he=?,sentiment=?,relevance=?,impact=?,materiality=?,thesis_effect=?,
            interpretation_he=?,analysis_status=?,analyzed_at=?,analysis_error=NULL,updated_at=? WHERE id=?""",
            (title_he, str(result.get("summary_he") or "")[:1000], sentiment, relevance, sentiment, materiality, thesis_effect,
             str(result.get("interpretation_he") or "")[:1500], "analyzed" if related else "irrelevant",
             stamp, stamp, row["id"]))
        cur.execute("UPDATE scanner_news_jobs SET status='done',attempts=attempts+1,last_error=NULL,updated_at=? WHERE id=?", (stamp, row["job_id"]))
        cur.execute("UPDATE scanner_news SET quality_version=?,duplicate_of=? WHERE id=?",
                    (result.get('quality_version', 0), result.get('duplicate_of') or None, row['id']))
        cur.execute("UPDATE scanner_news SET analysis_seconds=?,analysis_finished_at=? WHERE id=?",
                    (result.get('analysis_seconds'), _z() if at is None else stamp, row['id']))
        analyzed += 1
        if not publication_allowed(row):
            # Changing version algorithms or supplementing historical metadata
            # must not bypass old delivery ledgers and replay the backlog.
            audit(cur, row, result, reason='backlog_blocked', at=stamp)
            continue
        if result.get('duplicate_of'):
            personal_route = needs_personal_route(cur, row, result['duplicate_of'])
            if not personal_route:
                cur.execute("UPDATE scanner_news SET analysis_status='duplicate_event' WHERE id=?", (row['id'],))
            # Preserve provenance on the retained story; do not delete history.
            cur.execute("SELECT alternate_sources_json FROM scanner_news WHERE id=?", (result['duplicate_of'],))
            prior = cur.fetchone()
            if prior:
                links = _loads(prior['alternate_sources_json'], [])
                if not any(link.get('url') == row['url'] for link in links):
                    links.append({'url': row['url'], 'publisher': row['publisher'], 'published_at': row['published_at']})
                    cur.execute("UPDATE scanner_news SET alternate_sources_json=? WHERE id=?", (_json(links), result['duplicate_of']))
            if not personal_route:
                continue
            row['_personal_route_only'] = True
        if unvetoed and (reason := public_noise_reason(row) or
                         ('public_news_quoted_opinion' if result.get('_source_opinion') else None)):
            cur.execute("UPDATE scanner_news_jobs SET last_error=? WHERE id=?", (reason, row['job_id']))
            audit(cur, row, result, reason=reason, at=stamp)
            continue
        if row.get('quality_version') == -2:
            # Historical quality repair updates the dashboard, never replays
            # old headlines as new Telegram alerts.
            continue
        alerts += int(_queue_general_bulletin(cur, row, result, current, stamp))
        model_admitted = (related and relevance is not None and relevance >= feed_settings()["alert_min_relevance"] and
                          materiality in {"medium", "high"} and sentiment in {"positive", "negative", "mixed", "neutral"})
        from operation_mode import news_only
        source_watchlist = (news_only() and row.get('scope') == 'watchlist'
                            and result.get('quality_version') == PUBLIC_EDITORIAL_VERSION)
        if model_admitted or source_watchlist or unvetoed:
            cur.execute("""SELECT t.id,t.ticker,t.company FROM scanner_trade_news l JOIN scanner_trades t ON t.id=l.trade_id
                           WHERE l.news_id=? AND t.status='open' AND t.is_shadow=0 ORDER BY t.id""", (row["id"],))
            trade_rows = [dict(value) for value in cur.fetchall()] if model_admitted else []
            newly_alerted = False
            event_filter, event_values = _same_event_filter("seen", row)
            for trade in trade_rows:
                trade_id = int(trade["id"])
                cur.execute(f"""SELECT a.id FROM scanner_news_alerts a
                    JOIN scanner_news seen ON seen.id=a.news_id
                    WHERE a.trade_id=? AND a.alert_kind='material_update'
                      AND ({event_filter}) LIMIT 1""", (trade_id, *event_values))
                if not cur.fetchone():
                    cur.execute("INSERT INTO scanner_news_alerts(news_id,trade_id,alert_kind,event_version,created_at) VALUES(?,?,'material_update',?,?)",
                                (row["id"], trade_id, row.get("content_hash") or "v1", stamp)); newly_alerted = True
            if newly_alerted:
                linked_tickers = sorted({trade["ticker"] for trade in trade_rows})
                linked_companies = sorted({trade["company"] for trade in trade_rows if trade.get("company")})
                alert_row = {**row, "ticker": ", ".join(linked_tickers), "company": ", ".join(linked_companies),
                             "impact": sentiment, "materiality": materiality,
                             "summary_he": result.get("summary_he"), "interpretation_he": result.get("interpretation_he")}
                alerts += int(enqueue_telegram(cur, f"news:{row['id']}:{row.get('content_hash') or 'v1'}:{','.join(linked_tickers)}",
                                 "position_news", _news_alert_message(alert_row), published_at=row['published_at']))
            # A watched open position already receives the position alert above;
            # never send a second notification for the same news/version.
            verified = {str(value).upper() for value in _loads(row.get("verified_tickers_json"), [])}
            strict_verified = set(verified)
            # Priority-provider verified tickers are authoritative. Only fall
            # back to the legacy ticker when no verified mapping exists.
            if not verified and row.get("ticker"):
                verified.add(str(row["ticker"]).upper())
            position_tickers = {str(trade["ticker"]).upper() for trade in trade_rows}
            watchlist_groups = {ticker: watchlist_issuer_tickers(ticker, title=row["title"]) for ticker in verified}
            watchlist_tickers = {member for group in watchlist_groups.values() for member in group}
            watchlist_tickers.difference_update(member for ticker in position_tickers
                                                for member in watchlist_issuer_tickers(ticker))
            watched_tickers: set[str] = set()
            combined_watch = []
            watchlist_owns_notice = False
            if watchlist_tickers:
                placeholders = ",".join("?" for _ in watchlist_tickers)
                cur.execute(f"SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1 AND ticker IN ({placeholders})", tuple(sorted(watchlist_tickers)))
                watched = [dict(value) for value in cur.fetchall()]
                from news_public_importance import enabled as strict_watchlist_quality
                if strict_watchlist_quality():
                    watched = [value for value in watched
                               if _notification_subject(row, value["ticker"], value["company"] or "", watchlist=True)]
                from news_watchlist_editorial import (already_covered, decision,
                    enabled as watchlist_editorial_enabled, public_watchlist_subject)
                editorial = watchlist_editorial_enabled()
                for watched_row in sorted(watched, key=lambda value: (value["ticker"] not in verified, value["ticker"])):
                    ticker = watched_row["ticker"]
                    if ticker in watched_tickers:
                        continue
                    issuer_tickers = watchlist_issuer_tickers(ticker)
                    if unvetoed:
                        eligible, fact = public_watchlist_subject(row, ticker, watched_row["company"])
                        if not eligible:
                            continue
                        watchlist_owns_notice = True
                    else:
                        reason, fact = decision(row, ticker, watched_row["company"]) if editorial else (None, None)
                        if reason or (not model_admitted and (not editorial or not source_watchlist)):
                            continue
                    watched_tickers.update(issuer_tickers)
                    if fact and already_covered(cur, issuer_tickers, fact, row, current, company=watched_row["company"]):
                        continue
                    issuer_slots = ",".join("?" for _ in issuer_tickers)
                    version = row.get("content_hash") or "v1"
                    watch_filter, watch_values = _same_event_filter(
                        "seen", row, issuer_source_version=source_version if len(issuer_tickers) > 1 else None,
                        publication_version=version if publication_gate and unvetoed else None)
                    cur.execute(f"""SELECT 1 FROM scanner_news_watchlist_alerts a
                        JOIN scanner_news seen ON seen.id=a.news_id
                        WHERE a.ticker IN ({issuer_slots}) AND ({watch_filter}) LIMIT 1""",
                                (*issuer_tickers, *watch_values))
                    if cur.fetchone():
                        continue
                    cur.execute("INSERT INTO scanner_news_watchlist_alerts(news_id,ticker,event_version,created_at) VALUES(?,?,?,?)",
                                (row["id"], ticker, version, stamp))
                    alert_row = {**row, "ticker": ticker, "company": watched_row["company"],
                                 "impact": sentiment, "materiality": materiality,
                                 "summary_he": result.get("summary_he"), "interpretation_he": result.get("interpretation_he"),
                                 "quality_version": result.get("quality_version", 0)}
                    if unvetoed:
                        combined_watch.append(ticker)
                    else:
                        alerts += int(enqueue_telegram(cur, f"watchlist-news:{row['id']}:{version}:{ticker}",
                                         "watchlist_news", _watchlist_alert_message(alert_row), published_at=row['published_at']))
                if combined_watch:
                    tickers = sorted(combined_watch)
                    combined = {**alert_row, "ticker": ", ".join(tickers)}
                    alerts += int(queue_or_send(cur,combined,f"watchlist-news:{row['id']}:{version}:{','.join(tickers)}",
                        "watchlist_news",_watchlist_alert_message(combined),current,
                        title=title_he,detail=result.get('summary_he') or '',tickers=tickers))

            # A strict broadcast tier covers important company news for
            # the rotating scanner shortlist even when no position/watchlist
            # exists. It never duplicates a ticker already covered above or
            # suppresses a distinct later event merely because the ticker was busy.
            cfg = feed_settings()
            version = row.get("content_hash") or "v1"
            from news_public_importance import enabled as strict_public_quality, row_publication_check
            broad_quality = unvetoed or (model_admitted and materiality in {"medium", "high"}
                and relevance >= max(cfg["broad_alert_min_relevance"],.80 if strict_public_quality() else 0)
                and row_publication_check(row)[0])
            covered = {ticker for ticker, group in watchlist_groups.items() if watched_tickers.intersection(group)}
            uncovered = sorted(strict_verified - position_tickers - covered)
            if broad_quality and uncovered and not row.get('_personal_route_only') and not watchlist_owns_notice:
                allowed: list[str] = []
                stock_filter, stock_values = _same_event_filter(
                    "seen", row, publication_version=version if (
                        publication_gate and unvetoed and covers_general_stock(row)) else None)
                for ticker in uncovered:
                    if strict_public_quality() and not _notification_subject(row, ticker, _company_for_ticker(cur, ticker)):
                        continue
                    cur.execute(f"""SELECT 1 FROM scanner_news_broadcast_alerts a
                        JOIN scanner_news seen ON seen.id=a.news_id
                        WHERE a.channel='stock' AND a.ticker=? AND ({stock_filter}) LIMIT 1""",
                                (ticker, *stock_values))
                    if not cur.fetchone():
                        allowed.append(ticker)
                if allowed:
                    for ticker in allowed:
                        cur.execute("""INSERT INTO scanner_news_broadcast_alerts
                            (news_id,channel,ticker,event_version,created_at) VALUES(?,'stock',?,?,?)
                            ON CONFLICT(news_id,channel,ticker,event_version) DO NOTHING""",
                            (row["id"], ticker, version, stamp))
                    companies = [_company_for_ticker(cur, ticker) for ticker in allowed]
                    alert_row = {**row, "ticker": ", ".join(allowed), "company": ", ".join(companies),
                                 "title_he": result.get("title_he"),
                                 "impact": sentiment, "materiality": materiality,
                                 "summary_he": result.get("summary_he"),
                                 "interpretation_he": result.get("interpretation_he"),
                                 "quality_version": result.get("quality_version", 0)}
                    alerts += int(queue_or_send(cur,alert_row,f"stock-news:{row['id']}:{version}:{','.join(allowed)}",
                        "stock_news",_stock_broadcast_alert_message(alert_row),current,
                        title=alert_row.get("title_he") or alert_row["title"],
                        detail=result.get('summary_he') or '',tickers=allowed))

        if alerts==alerts_before:
            from news_public_importance import row_publication_check
            public_reason=row_publication_check(row)[1]
            if public_reason:audit(cur,row,result,reason=public_reason,at=stamp)
        publication_outcome(cur, row, result, alerts - alerts_before, stamp)

    return analyzed, alerts, errors


def provider_statuses() -> list[dict[str, Any]]:
    conn = get_db_connection(); cur = conn.cursor()
    cur.execute("SELECT * FROM scanner_news_providers ORDER BY provider")
    rows = [dict(row) for row in cur.fetchall()]; conn.close()
    return rows


def run_position_summary_cycle(at: datetime | None = None) -> dict[str, Any]:
    """Mark due six-hour reviews and reuse already collected/analyzed news.

    A due review triggers an immediate priority Yahoo refresh by moving its
    provider checkpoint forward; unchanged items are not sent back to Ollama.
    """
    current, stamp = _now(at), _z(at)
    conn = get_db_connection(); cur = conn.cursor()
    cur.execute("""SELECT n.ticker,n.last_success_at FROM scanner_news_schedule n
                   JOIN scanner_trades t ON t.ticker=n.ticker AND t.status='open' AND t.is_shadow=0
                   WHERE n.next_due_at<=? GROUP BY n.ticker,n.last_success_at""", (stamp,))
    due = [dict(row) for row in cur.fetchall()]; conn.close()
    if not due:
        from scanner_engine import set_service_status
        set_service_status("position_news", "idle", "No open positions due for a six-hour review", success=True)
        return {"checked": 0, "new": 0, "errors": []}
    before = {}
    conn = get_db_connection(); cur = conn.cursor()
    for row in due:
        cur.execute("SELECT COUNT(*) count FROM scanner_trade_news l JOIN scanner_trades t ON t.id=l.trade_id WHERE t.ticker=?", (row["ticker"],))
        before[row["ticker"]] = int(cur.fetchone()["count"])
    # One priority-provider call covers all due/open tickers and remains separate
    # from price monitoring. A rate-limit/backoff window is never bypassed.
    cur.execute("SELECT status,next_check_at FROM scanner_news_providers WHERE provider='yahoo_priority'")
    provider = cur.fetchone()
    cooling_down = bool(provider and provider["status"] in {"rate_limited", "error"}
                        and _parse_time(provider["next_check_at"]) > current)
    if not cooling_down:
        cur.execute("UPDATE scanner_news_providers SET next_check_at=? WHERE provider='yahoo_priority'", (stamp,))
    conn.commit(); conn.close()
    feed = ({"errors": ["yahoo_priority:backoff"], "items_inserted": 0}
            if cooling_down else run_feed_cycle({"yahoo_priority": _fetch_yahoo_priority}, current, force=True))
    analysis = analyze_news_jobs(at=current) if not feed["errors"] else {"analyzed": 0}
    errors = list(dict.fromkeys([*feed["errors"], *analysis.get("errors", [])]))
    cfg_hours = float(os.getenv("STOCK_SCANNER_POSITION_NEWS_INTERVAL_HOURS", "6"))
    next_due = _z(current + (timedelta(minutes=15) if errors
                             else timedelta(hours=max(1, min(48, cfg_hours)))))
    total_new = 0
    conn = get_db_connection(); cur = conn.cursor()
    for row in due:
        cur.execute("SELECT COUNT(*) count FROM scanner_trade_news l JOIN scanner_trades t ON t.id=l.trade_id WHERE t.ticker=?", (row["ticker"],))
        added = max(0, int(cur.fetchone()["count"]) - before[row["ticker"]]); total_new += added
        status = "error" if errors else "new" if added else "no_new"
        if errors:
            summary_he = ("בדיקת החדשות נכשלה; לא ניתן לקבוע אם התפרסמו ידיעות חדשות."
                          if feed["errors"] else "איסוף החדשות הושלם, אך ניתוח AI נכשל. הסקירה לא הושלמה בהצלחה.")
        elif not added:
            summary_he = "הסקירה הושלמה; לא נמצאו ידיעות חדשות לפוזיציה."
        else:
            cur.execute("""SELECT DISTINCT n.id,n.analysis_status,n.interpretation_he FROM scanner_news n
                           JOIN scanner_trade_news l ON l.news_id=n.id
                           JOIN scanner_trades t ON t.id=l.trade_id
                           WHERE t.ticker=? AND t.status='open' AND t.is_shadow=0 AND l.linked_at>=?
                           ORDER BY n.id DESC LIMIT 20""", (row["ticker"], row["last_success_at"] or ""))
            related = [dict(item) for item in cur.fetchall()]
            analyzed_count = sum(item["analysis_status"] == "analyzed" for item in related)
            latest_interpretation = next((str(item["interpretation_he"]) for item in related
                                          if item["analysis_status"] == "analyzed" and item["interpretation_he"]), "")
            summary_he = f"נאספו {added} ידיעות חדשות; {analyzed_count} נותחו." + (
                f" הערכה אחרונה: {latest_interpretation[:300]}" if latest_interpretation else
                " הניתוח שנותר ממשיך בתור נפרד.")
        cur.execute("""UPDATE scanner_news_schedule SET last_attempt_at=?,
            last_success_at=CASE WHEN ? THEN last_success_at ELSE ? END,
            next_due_at=?,status=?,error=?,summary_he=? WHERE ticker=?""",
            (stamp, bool(errors), stamp, next_due, status,
             ",".join(errors) if errors else None, summary_he, row["ticker"]))
    conn.commit(); conn.close()
    from scanner_engine import set_service_status
    set_service_status("position_news", "error" if errors else "no_new" if not total_new else "ok",
                       f"six_hour_reviews={len(due)} new_links={total_new} analyzed={analysis['analyzed']}", success=not errors)
    return {"checked": len(due), "new": total_new, "errors": errors}
