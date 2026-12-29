"""Bounded SEC decision evidence. No news publication or trading side effects.

Collection is a scanner-role background job; decision reads use immutable,
precomputed snapshots. Filings are untrusted data, never executable prompts.
"""
from __future__ import annotations

import hashlib
import logging
import json
import os
import re
import requests
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

from database import get_db_connection
from sec_activity_topics import BENEFICIAL_FORMS
from sec_transport import fetch

POLICY = "sec-intelligence-v1"
PARSER = "sec-structured-v2"
INDEX_OBSERVATION_VERSION = "index-observation-v2"
MAX_PENDING = 600
INITIAL_DISCOVERY_DAYS = 90
SUBMISSIONS_MAX_BYTES = 8_000_000
FORMS = {"4", "4/A", "10-Q", "10-Q/A", "10-K", "10-K/A", "8-K", "8-K/A"}
FINANCIAL_TAGS = {
    "Revenues": "revenue", "RevenueFromContractWithCustomerExcludingAssessedTax": "revenue",
    "OperatingIncomeLoss": "operating_income", "NetCashProvidedByUsedInOperatingActivities": "operating_cash_flow",
    "CashAndCashEquivalentsAtCarryingValue": "cash", "LongTermDebtCurrent": "current_debt",
    "LongTermDebtNoncurrent": "long_term_debt", "CommonStockSharesOutstanding": "shares_outstanding",
}
DEI_TAGS = {"EntityCommonStockSharesOutstanding": "shares_outstanding"}


def research_controls() -> dict:
    """Bounded, uncalibrated SEC research weights; invalid config fails closed."""
    def bounded(name: str, default: float, low: float, high: float) -> float:
        value = float(os.getenv(name, str(default)))
        if not low <= value <= high:
            raise ValueError(f"invalid_{name.lower()}")
        return value
    raw_windows = os.getenv("SEC_INTELLIGENCE_PURCHASE_WINDOWS_DAYS", "7,30,90")
    try:
        windows = tuple(int(value.strip()) for value in raw_windows.split(","))
    except ValueError as exc:
        raise ValueError("invalid_sec_purchase_windows") from exc
    if len(windows) != 3 or tuple(sorted(set(windows))) != windows or not 1 <= windows[0] <= windows[-1] <= 180:
        raise ValueError("invalid_sec_purchase_windows")
    return {"purchase_windows_days": windows,
            "purchase_weight": bounded("SEC_INTELLIGENCE_PURCHASE_WEIGHT", .01, 0, .02),
            "financial_weight": bounded("SEC_INTELLIGENCE_FINANCIAL_WEIGHT", .01, 0, .02),
            "adjustment_cap": bounded("SEC_INTELLIGENCE_ADJUSTMENT_CAP", .10, 0, .10),
            "material_change_pct": bounded("SEC_INTELLIGENCE_MATERIAL_CHANGE_PCT", 10, 5, 30),
            "material_margin_pp": bounded("SEC_INTELLIGENCE_MATERIAL_MARGIN_PP", 2, 1, 10)}


def mode() -> str:
    value = os.getenv("SEC_INTELLIGENCE_MODE", "off").lower()
    return value if value in {"off", "shadow", "paper"} else "off"


def killed() -> bool:
    return os.getenv("SEC_INTELLIGENCE_KILL_SWITCH", "false").lower() == "true"


def _z(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timezone_required")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timezone_required")
    return parsed.astimezone(timezone.utc)


def _hash(*values) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _text(node, path: str) -> str:
    found = node.find(path)
    return (found.text or "").strip() if found is not None else ""


def _number(value: str) -> float | None:
    try:
        number = float(value)
        return number if __import__("math").isfinite(number) else None
    except (ValueError, TypeError):
        return None


def _xml(raw: bytes):
    if len(raw) > 2_000_000 or re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
        raise ValueError("unsafe_sec_xml")
    return ET.fromstring(raw)


def _owner_ids(root) -> list[dict]:
    owners = []
    for node in root.findall("reportingOwner"):
        cik = _text(node, "reportingOwnerId/rptOwnerCik")
        if cik.isdigit():
            relation = node.find("reportingOwnerRelationship")
            owner = {"cik": cik.zfill(10), "name": _text(node, "reportingOwnerId/rptOwnerName")[:120]}
            for key, field in (("director", "isDirector"), ("officer", "isOfficer"),
                               ("ten_percent", "isTenPercentOwner")):
                owner[key] = relation is not None and _text(relation, field).lower() in {"1", "true"}
            if relation is not None:
                if owner["officer"] and (title := _text(relation, "officerTitle")):
                    owner["officer_title"] = title[:120]
                if _text(relation, "isOther").lower() in {"1", "true"} and (other := _text(relation, "otherText")):
                    owner["other_relationship"] = other[:120]
            owners.append(owner)
    return owners


def parse_form4(raw: bytes, accession: str, expected_issuer: str) -> dict:
    """Interpret XML codes literally; P/acquired is not proof of open-market trade."""
    root = _xml(raw)
    document_type = _text(root, "documentType").upper()
    if document_type not in {"4", "4/A"}:
        raise ValueError("ownership_form_invalid")
    issuer = _text(root, "issuer/issuerCik")
    if not issuer.isdigit() or issuer.zfill(10) != expected_issuer:
        raise ValueError("issuer_cik_mismatch")
    owners = _owner_ids(root)
    if not owners:
        raise ValueError("reporting_owner_missing")
    footnotes = {node.get("id"): (node.text or "").strip()[:1200]
                 for node in root.findall("footnotes/footnote")}
    transactions = []
    amendment = document_type == "4/A"
    for table, path in (("non_derivative", "nonDerivativeTable/nonDerivativeTransaction"),
                        ("derivative", "derivativeTable/derivativeTransaction")):
        for index, node in enumerate(root.findall(path)):
            code = _text(node, "transactionCoding/transactionCode").upper()
            side = _text(node, "transactionAmounts/transactionAcquiredDisposedCode/value").upper()
            shares = _number(_text(node, "transactionAmounts/transactionShares/value"))
            price = _number(_text(node, "transactionAmounts/transactionPricePerShare/value"))
            refs = [footnotes.get(n.get("id"), "") for n in node.findall(".//footnoteId")]
            notes = " ".join(filter(None, refs))[:1600]
            plan_flag = _text(node, "transactionCoding/aff10b5One").lower()
            if plan_flag in {"1", "true"}:
                plan = True
            elif plan_flag in {"0", "false"}:
                plan = False
            elif (re.search(r"pursuant to.{0,80}10b5[- ]?1", notes, re.I)
                  and not re.search(r"not pursuant to.{0,80}10b5[- ]?1", notes, re.I)):
                plan = True
            else:
                plan = "unknown"
            private = (True if re.search(r"privat(?:e|ely) (?:placement|negotiat|purchase)", notes, re.I)
                       and not re.search(r"not privat(?:e|ely) (?:placement|negotiat|purchase)", notes, re.I)
                       else "unknown")
            security = _text(node, "securityTitle/value")[:160]
            date = _text(node, "transactionDate/value")
            category = ("purchase" if table == "non_derivative" and code == "P" and side == "A"
                        and shares is not None and shares > 0 and price is not None and price > 0
                        and re.search(r"(?:common|ordinary|class [a-z] (?:share|stock))", security, re.I)
                        else "derivative" if table == "derivative" else "other")
            # 4/A requires a verified parent before it can contribute a purchase.
            if amendment and category == "purchase":
                category = "amendment_unlinked"
            tx = {"issuer_cik": issuer.zfill(10), "owners": owners, "table": table,
                  "transaction_code": code, "acquired_disposed": side, "security": security,
                  "transaction_at": date, "shares": shares, "price": price,
                  "value": round(shares * price, 2) if shares is not None and price is not None and price > 0 else None,
                  "post_shares": _number(_text(node, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")),
                  "ownership": _text(node, "ownershipNature/directOrIndirectOwnership/value") or "unknown",
                  "plan_10b5_1": plan, "private": private, "footnotes": notes,
                  "purchase_policy_bucket": ("scheduled_or_private" if plan is True or private is True
                                             else "execution_character_unknown"),
                  "category": category, "event_id": _hash(accession, table, index),
                  "transaction_key": _hash(issuer, tuple(sorted(o["cik"] for o in owners)), date,
                                           security.lower(), code, side, table, index)}
            transactions.append(tx)
    return {"issuer_cik": issuer.zfill(10), "issuer": _text(root, "issuer/issuerName")[:180],
            "form": document_type,
            "period_of_report": _text(root, "periodOfReport"),
            "owners": owners, "transactions": transactions, "amendment": amendment}


def _comparable(current: dict, prior: dict) -> bool:
    """Equal concept, unit and fiscal duration; never quarter vs YTD."""
    if (current.get("unit") != prior.get("unit") or current.get("tag") != prior.get("tag")
            or current.get("namespace") != prior.get("namespace")):
        return False
    try:
        end_delta = (_time(current["end"] + "T00:00:00Z") - _time(prior["end"] + "T00:00:00Z")).days
        if not 358 <= end_delta <= 372:
            return False
        starts = (current.get("start"), prior.get("start"))
        if bool(starts[0]) != bool(starts[1]):
            return False
        if starts[0]:
            length = [(_time(x["end"] + "T00:00:00Z") - _time(x["start"] + "T00:00:00Z")).days
                      for x in (current, prior)]
            return abs(length[0] - length[1]) <= 7 and all(70 <= n <= 110 or 350 <= n <= 380 for n in length)
        return True
    except (ValueError, KeyError, TypeError):
        return False


def companyfacts_comparisons(payload: dict, accession: str, accepted_at: str) -> list[dict]:
    result = []
    issuer_cik = str(payload.get("cik") or "").zfill(10)
    source_url = (f"https://data.sec.gov/api/xbrl/companyfacts/CIK{issuer_cik}.json"
                  if payload.get("cik") and issuer_cik.isdigit() and len(issuer_cik) == 10 else None)
    for namespace, tag, metric in [*(('us-gaap', tag, metric) for tag, metric in FINANCIAL_TAGS.items()),
                                   *(('dei', tag, metric) for tag, metric in DEI_TAGS.items())]:
        concept = ((payload.get("facts") or {}).get(namespace) or {}).get(tag) or {}
        for unit, facts in (concept.get("units") or {}).items():
            if unit not in {"USD", "shares"} or (metric == "shares_outstanding") != (unit == "shares"):
                continue
            current = [dict(f, namespace=namespace, tag=tag, unit=unit) for f in facts
                       if f.get("accn") == accession and f.get("form") in {"10-Q", "10-K", "10-Q/A", "10-K/A"}
                       and _number(f.get("val")) is not None]
            for fact in current[:4]:
                prior = [dict(f, namespace=namespace, tag=tag, unit=unit) for f in facts if f.get("accn") != accession
                         and f.get("filed", "") < accepted_at[:10] and _number(f.get("val")) is not None
                         and _comparable(fact, dict(f, namespace=namespace, tag=tag, unit=unit))]
                prior.sort(key=lambda f: (f.get("filed", ""), f.get("accn", "")), reverse=True)
                row = {"metric": metric, "namespace": namespace, "tag": tag, "unit": unit, "start": fact.get("start"),
                       "end": fact.get("end"), "value": fact["val"], "accession": accession,
                       "source_url": source_url,
                       "previous": None, "change_pct": None, "reason": "no_comparable_prior"}
                if prior:
                    previous = prior[0]
                    row["previous"] = {"value": previous["val"], "accession": previous["accn"],
                                       "start": previous.get("start"), "end": previous.get("end"),
                                       "filed": previous["filed"], "source_url": source_url}
                    if previous["val"] != 0:
                        row["change_pct"] = round((fact["val"] / previous["val"] - 1) * 100, 3)
                        row["reason"] = "comparable_prior"
                    else:
                        row["reason"] = "zero_denominator"
                result.append(row)
    matched = {}
    for row in result:
        if row["metric"] in {"revenue", "operating_income"} and row["reason"] == "comparable_prior":
            matched.setdefault((row.get("start"), row.get("end")), {}).setdefault(row["metric"], row)
    for (start, end), pair in matched.items():
        revenue, operating = pair.get("revenue"), pair.get("operating_income")
        if not revenue or not operating:
            continue
        prior_revenue, prior_operating = revenue["previous"], operating["previous"]
        if (revenue["value"] <= 0 or prior_revenue["value"] <= 0
                or (prior_revenue["accession"], prior_revenue["start"], prior_revenue["end"])
                != (prior_operating["accession"], prior_operating["start"], prior_operating["end"])):
            continue
        current_margin = 100 * operating["value"] / revenue["value"]
        prior_margin = 100 * prior_operating["value"] / prior_revenue["value"]
        result.append({"metric": "operating_margin", "namespace": "derived", "tag": "operating_income/revenue",
                       "unit": "percent", "start": start, "end": end, "accession": accession,
                       "value": round(current_margin, 3), "previous": {
                           "value": round(prior_margin, 3), "accession": prior_revenue["accession"],
                           "start": prior_revenue["start"], "end": prior_revenue["end"]},
                       "change_pp": round(current_margin-prior_margin, 3),
                       "reason": "comparable_prior", "source_url": source_url,
                       "source_facts": [revenue["tag"], operating["tag"]]})
    return result[:40]


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip, self.length = [], 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip and self.length < 24000:
            part = data[:24000-self.length]
            self.parts.append(part)
            self.length += len(part)


def parse_8k_exhibit(raw: bytes) -> dict:
    if len(raw) > 1_000_000:
        raise ValueError("sec_exhibit_too_large")
    parser = _Text()
    parser.feed(raw.decode("utf-8", "replace"))
    text = " ".join(" ".join(parser.parts).split())[:24000]
    hits = [text[max(0, match.start()-100):match.end()+250] for match in
            list(re.finditer(r"\b(?:guidance|outlook|forecast)\b", text, re.I))[:3]]
    concrete = [hit for hit in hits if re.search(
        r"\b(?:raise[sd]?|increase[sd]?|lower[sd]?|cut[s]?|reduce[sd]?|revis(?:e|ed)|update[sd]?)\b", hit, re.I)
        and re.search(r"\b(?:FY\s?\d{2,4}|fiscal|quarter|20\d{2})\b", hit, re.I)]
    return {"guidance_mentions": hits, "specific_guidance_updates": concrete[:2],
            "comparison": "unknown_without_same_period_prior"}


def _source_url(cik: str, accession: str, document: str) -> str:
    if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        raise ValueError("invalid_accession")
    if not re.fullmatch(r"(?:xsl[A-Za-z0-9_]+/)?[A-Za-z0-9_.-]{1,180}", document):
        raise ValueError("invalid_sec_document_name")
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{document}"


def _document_url(job: dict) -> str:
    """Resolve only SEC's presentation prefix, never an arbitrary HTML link.

    The xsl directory renders ownership XML as HTML. Fetch the original file
    under the same verified issuer/accession before applying the strict XML
    parser. Neither external entities nor document-size guards are relaxed.
    """
    document = job['primary_document']
    expected = _source_url(job['issuer_cik'], job['accession'], document)
    if job['source_url'] != expected:
        raise ValueError('sec_source_metadata_mismatch')
    if job['form'] in ({'4', '4/A'} | BENEFICIAL_FORMS) and re.fullmatch(
            r'xsl[A-Za-z0-9_]+/[A-Za-z0-9_.-]{1,180}\.xml', document):
        return _source_url(job['issuer_cik'], job['accession'], document.split('/', 1)[1])
    return expected


def _processing_error_code(exc: Exception) -> str:
    """Persist bounded identifiers, never arbitrary response text/URLs."""
    allowed = {'unsafe_sec_xml', 'ownership_form_invalid', 'issuer_cik_mismatch',
               'reporting_owner_missing', 'ownership_xml_missing', 'xbrl_issuer_mismatch',
               'sec_exhibit_too_large', 'unsupported_form', 'invalid_accession',
               'invalid_sec_document_name', 'sec_source_metadata_mismatch',
               'sec_url_not_allowlisted', 'sec_query_not_allowlisted',
               'sec_host_path_mismatch', 'sec_response_not_plain_200',
               'sec_document_too_large'}
    return str(exc) if isinstance(exc, ValueError) and str(exc) in allowed else type(exc).__name__


def _discovery_error_code(exc: Exception) -> str:
    """Small safe vocabulary; never retain raw provider/exception text."""
    known = {'submissions_issuer_mismatch', 'invalid_sec_continuation_file',
             'invalid_sec_submissions_structure', 'sec_unexpected_not_modified',
             'sec_document_too_large', 'sec_response_not_plain_200',
             'sec_url_not_allowlisted', 'sec_host_path_mismatch',
             'sec_query_not_allowlisted', 'sec_operator_contact_required'}
    if isinstance(exc, ValueError) and str(exc) in known:
        return str(exc)
    classes = {'ValueError', 'JSONDecodeError', 'TypeError', 'RuntimeError',
               'HTTPError', 'Timeout', 'ConnectionError', 'DeferredProviderError'}
    return type(exc).__name__ if type(exc).__name__ in classes else 'unknown_discovery_error'


def _rows(payload: dict, key: str):
    if not isinstance(payload, dict):
        raise ValueError('invalid_sec_submissions_structure')
    if key == 'recent' and not isinstance(payload.get('filings', {}), dict):
        raise ValueError('invalid_sec_submissions_structure')
    recent = payload.get("filings", {}).get(key, {}) if key == "recent" else payload
    if not isinstance(recent, dict) or not isinstance(recent.get('accessionNumber', []), list):
        raise ValueError('invalid_sec_submissions_structure')
    accessions = recent.get("accessionNumber") or []
    for index, accession in enumerate(accessions):
        yield {name: values[index] if index < len(values) else None
               for name, values in recent.items() if isinstance(values, list)} | {"accessionNumber": accession}


def _discovery_rows(rows, seen: datetime, *, initial: bool, stop_accession=None):
    """Apply the documented initial horizon, not the 400-day retention horizon.

    Outage recovery with a known accession still visits the retained history.
    Missing/invalid acceptance metadata must be processed as unknown, never used
    to claim a time boundary. Previously stored jobs/decisions are not altered.
    """
    cutoff = seen - timedelta(days=INITIAL_DISCOVERY_DAYS)
    for row in rows:
        if stop_accession and row.get('accessionNumber') == stop_accession:
            return  # Normal delta: entries behind the completed marker are old.
        if initial:
            try:
                if _time(row.get('acceptanceDateTime')) < cutoff:
                    continue
            except (TypeError, ValueError, AttributeError):
                pass
        yield row


def save_universe(universe: dict, mapping: dict, at: datetime) -> tuple[str, dict[str, str]]:
    """Only exact issuer CIK/ticker matches are decision eligible."""
    reverse: dict[str, set[str]] = {}
    for cik, symbols in mapping.items():
        if not re.fullmatch(r"\d{10}", str(cik)):
            continue
        for ticker in symbols:
            if ticker in universe:
                reverse.setdefault(ticker, set()).add(cik)
    verified = {ticker: next(iter(ciks)) for ticker, ciks in reverse.items() if len(ciks) == 1}
    members = {ticker: {"company": value["company"], "indexes": value["indexes"],
                         "issuer_cik": verified.get(ticker),
                         "mapping": "verified" if ticker in verified else "unknown_or_ambiguous"}
               for ticker, value in universe.items()}
    observed_at = _z(at)
    provenance = {"provenance": INDEX_OBSERVATION_VERSION, "observed_at": observed_at,
                  "sources": list(getattr(universe, "index_sources", ("sp500", "nasdaq100")))}
    # Separate from legacy date-only IDs so a trustworthy observation of the
    # same members cannot collide with a potentially re-dated legacy snapshot.
    snapshot_id = _hash(provenance, members)
    with get_db_connection() as conn:
        conn.execute("""INSERT INTO si_universe_snapshots(id,observed_at,sources_json,members_json)
            VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING""",
            (snapshot_id, observed_at, _json(provenance), _json(members)))
        conn.commit()
    return snapshot_id, verified


class QueueFull(Exception):
    pass


def _queue_filing(row: dict, cik: str, symbols: list[str], snapshot_id: str,
                  seen: datetime, budget: list[int]) -> bool:
    accession = str(row.get("accessionNumber") or "")
    form = str(row.get("form") or "").upper()
    if form not in (FORMS | BENEFICIAL_FORMS) or not symbols or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        return False
    accepted = row.get("acceptanceDateTime")
    if form in BENEFICIAL_FORMS:
        from sec_activity_topics import destination
        if destination('ownership_activity', accepted, seen) is None:
            return False
    error = None
    try:
        accepted_at = _z(_time(accepted))
        if _time(accepted_at) > seen + timedelta(minutes=10):
            raise ValueError("future_acceptance_time")
        from sec_history import history_days
        if _time(accepted_at) < seen - timedelta(days=history_days()):
            # Archived/pruned accessions must not be recollected as fresh jobs.
            # This is an explicit storage/context boundary, not negative evidence.
            return False
        url = _source_url(cik, accession, str(row.get("primaryDocument") or ""))
    except (TypeError, ValueError):
        accepted_at = None
        url = _source_url(cik, accession, "index.json")
        error = "invalid_or_missing_primary_metadata"
    with get_db_connection() as conn:
        if conn.execute("SELECT 1 FROM si_filing_jobs WHERE accession=?", (accession,)).fetchone():
            return False
        if budget[0] <= 0:
            raise QueueFull("sec_filing_queue_capacity")
        cur = conn.execute("""INSERT INTO si_filing_jobs(accession,issuer_cik,tickers_json,form,
            accepted_at,published_at,first_seen_at,source_url,primary_document,status,universe_snapshot_id,error_code)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(accession) DO NOTHING""",
            (accession, cik, _json(sorted(symbols)), form, accepted_at, accepted_at, _z(seen), url,
             str(row.get("primaryDocument") or "")[:180], "unsupported" if error else "queued",
             snapshot_id, error))
        inserted = bool(cur.rowcount)
        conn.commit()
    budget[0] -= int(inserted and not error)
    return inserted


def _user_agent() -> str:
    value = os.getenv("NEWS_SEC_USER_AGENT", "").strip()
    if not re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise ValueError("NEWS_SEC_USER_AGENT_requires_real_operator_contact")
    return value


def _prior_issuers(now):
    # Old rows stored index names and the discovery time, not the original
    # index observation; legacy caches may have already been re-dated. Keep
    # those immutable historical rows for existing filing jobs but do not
    # guess their age or use them as new fallback discovery membership.
    with get_db_connection() as conn:
        row = conn.execute("""SELECT id,observed_at,sources_json,members_json FROM si_universe_snapshots
            WHERE observed_at>=? AND observed_at<=? AND sources_json LIKE ?
            ORDER BY observed_at DESC,id DESC LIMIT 1""",
            (_z(now - timedelta(days=7)), _z(now),
             '%"provenance":"' + INDEX_OBSERVATION_VERSION + '"%')).fetchone()
    if not row:
        return None, {}
    try:
        observed = _time(row['observed_at'])
        provenance = json.loads(row['sources_json'])
        members = json.loads(row['members_json'])
        if (not now - timedelta(days=7) <= observed <= now
                or provenance != {"provenance": INDEX_OBSERVATION_VERSION,
                                  "observed_at": _z(observed), "sources": ["sp500", "nasdaq100"]}
                or not isinstance(members, dict)
                or _hash(provenance, members) != row['id']):
            return None, {}
    except (TypeError, ValueError, KeyError, IndexError):
        return None, {}
    return row['id'], {symbol: member['issuer_cik'] for symbol, member in members.items()
                       if isinstance(member, dict) and member.get('mapping') == 'verified'
                       and re.fullmatch(r'[0-9]{10}', str(member.get('issuer_cik') or ''))}


def _revalidate_prior(prior, mapping):
    current = {}
    for cik, symbols in mapping.items():
        for ticker in symbols:
            if ticker in prior:
                current.setdefault(ticker, set()).add(cik)
    return {symbol: cik for symbol, cik in prior.items() if current.get(symbol) == {cik}}


def _discovery_read(stage, read, *args, **kwargs):
    """Identify a failing stage without retaining URLs, headers or exception messages."""
    try:
        return read(*args, **kwargs)
    except (OSError, RuntimeError, ValueError) as exc:
        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            failure = f"http_{exc.response.status_code}"
        elif isinstance(exc, (requests.Timeout, TimeoutError)):
            failure = "timeout"
        elif isinstance(exc, requests.ConnectionError):
            failure = "connection"
        else:
            failure = "unavailable"
        logging.getLogger(__name__).warning("SEC discovery stage=%s failure=%s", stage, failure)
        raise


def discover_cycle(now: datetime | None = None, *, universe=None, mapping=None) -> dict:
    """Round robin over the entire configured universe, never a watchlist."""
    research_controls()  # Reject invalid policy before network or checkpoint writes.
    now = now or datetime.now(timezone.utc)
    from stock_scanner import UniverseSnapshot, load_universe
    from news_pipeline import _sec_ticker_map

    from operation_mode import news_only

    fallback = False
    observed_at = now
    if universe is None:
        try:
            universe = _discovery_read("index_membership", load_universe)
            if isinstance(universe, UniverseSnapshot):
                observed_at = datetime.fromtimestamp(universe.fetched_at, tz=timezone.utc)
                # A successful request can finish just after the cycle starts.
                # Never clamp a future disk timestamp or re-date cached members.
                if universe.fetched:
                    observed_at = min(now, observed_at)
                if universe.degraded or not now - timedelta(days=7) <= observed_at <= now:
                    raise RuntimeError("index_cache_not_fresh")
        except (OSError, RuntimeError, ValueError):
            if not news_only():
                raise
            snapshot_id, prior = _prior_issuers(now)
            if not prior:
                raise
            fallback = True
            universe = prior
    if mapping is None:
        agent = _discovery_read("operator_identity", _user_agent)
        mapping = _discovery_read("issuer_mapping", _sec_ticker_map, agent, now, universe=universe)
    if fallback:
        verified = _revalidate_prior(prior, mapping)
    else:
        snapshot_id, verified = save_universe(universe, mapping, observed_at)
    ciks = sorted(set(verified.values()))
    if not ciks:
        return {"status": "degraded", "reason": "no_verified_issuer_mapping", "queued": 0}
    with get_db_connection() as conn:
        row = conn.execute("SELECT value_json FROM scanner_settings WHERE key='si_discovery_offset'").fetchone()
    offset = int(json.loads(row["value_json"])["offset"]) % len(ciks) if row else 0
    limit = min(8, len(ciks))
    selected = (ciks[offset:] + ciks[:offset])[:limit]
    with get_db_connection() as conn:
        pending = conn.execute("SELECT count(*) n FROM si_filing_jobs WHERE status IN ('queued','retry')").fetchone()["n"]
    remaining = max(0, MAX_PENDING - pending)
    # Allocate bounded fair shares, not the entire queue to the first issuer.
    share = max(1, remaining // len(selected))
    queued, errors, checked, failure_details = 0, [], 0, []
    for cik in selected:
        if not remaining:
            errors.append("sec_filing_queue_capacity")
            break  # No request or cursor advance for issuers not visited.
        checked += 1
        budget = [min(share, remaining)]
        allowance = budget[0]
        with get_db_connection() as conn:
            checkpoint = conn.execute("SELECT * FROM si_checkpoints WHERE issuer_cik=?", (cik,)).fetchone()
        prior = dict(checkpoint) if checkpoint else {}
        initial = (not prior.get('last_accession') or
                   bool(prior.get('catchup_active') and not prior.get('catchup_marker')))
        if prior.get("retry_after") and _time(prior["retry_after"]) > now:
            continue
        phase = 'recent_fetch'
        try:
            raw, meta = fetch(f"https://data.sec.gov/submissions/CIK{cik}.json", _user_agent(),
                              max_bytes=SUBMISSIONS_MAX_BYTES,
                              etag="" if prior.get("catchup_active") else prior.get("etag") or "")
            if raw is not None:
                phase = 'recent_metadata'
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError('invalid_sec_submissions_structure')
                if str(payload.get("cik", "")).zfill(10) != cik:
                    raise ValueError("submissions_issuer_mismatch")
                symbols = sorted(t for t, issuer in verified.items() if issuer == cik)
                marker = prior.get('last_accession')
                delta_marker = ((prior.get('catchup_marker') if prior.get('catchup_active') else marker)
                                if not initial else None)
                phase = 'queue_recent'
                # Keep SEC's columnar payload; do not build 26k row dictionaries
                # for active issuers whose valid metadata exceeds the old 4 MB cap.
                for entry in _discovery_rows(_rows(payload, 'recent'), now, initial=initial, stop_accession=delta_marker):
                    queued += int(_queue_filing(entry, cik, symbols, snapshot_id, now, budget))
                accessions = (payload['filings']['recent'].get('accessionNumber') or [])
                files = sorted((payload.get("filings") or {}).get("files") or [],
                               key=lambda f: str(f.get("filingTo") or ""), reverse=True)
                catchup = bool(prior.get("catchup_active")) or bool(
                    files and (not marker or marker not in set(accessions)))
                catchup_marker = prior.get("catchup_marker") if prior.get("catchup_active") else marker
                if catchup_marker and catchup_marker in set(accessions):
                    catchup = False  # The completed recent delta reached its original marker.
                # If an outage eclipsed the compact recent block, read one
                # official continuation file per turn; never trust page one.
                older_index = int(prior.get("older_file_index") or 0) if prior.get("catchup_active") else 0
                if files and catchup and older_index < len(files):
                    item = files[older_index]
                    filename = str(item.get("name") or "")
                    phase = 'continuation_metadata'
                    if not re.fullmatch(r'CIK' + cik + r'-submissions-\d{3}\.json', filename):
                        raise ValueError('invalid_sec_continuation_file')
                    phase = 'continuation_fetch'
                    older_raw, _ = fetch("https://data.sec.gov/submissions/" + filename,
                                         _user_agent(), max_bytes=4_000_000)
                    if older_raw is None:
                        raise ValueError('sec_unexpected_not_modified')
                    older_rows = list(_rows(json.loads(older_raw), "older"))
                    phase = 'queue_continuation'
                    for entry in _discovery_rows(older_rows, now, initial=initial):
                        queued += int(_queue_filing(entry, cik, symbols, snapshot_id, now, budget))
                    if catchup_marker and any(r["accessionNumber"] == catchup_marker for r in older_rows):
                        catchup = False
                    # An unknown timestamp is NOT evidence of crossing the
                    # existing 90-day initial-discovery boundary. Finish the
                    # remaining official pages instead of comparing '' to a date.
                    try:
                        older_dates = [_time(r.get('acceptanceDateTime')) for r in older_rows]
                    except (TypeError, ValueError, AttributeError):
                        older_dates = []
                    if (not catchup_marker and older_dates and
                            all(t <= now+timedelta(minutes=10) for t in older_dates) and
                            min(t.date() for t in older_dates) < (now-timedelta(days=INITIAL_DISCOVERY_DAYS)).date()):
                        catchup = False
                    older_index += 1
                    if older_index >= len(files):
                        catchup = False
                else:
                    catchup = False
                with get_db_connection() as conn:
                    conn.execute("""INSERT INTO si_checkpoints(issuer_cik,last_checked_at,last_accession,etag,older_file_index,
                        catchup_active,catchup_marker,retry_after,error_code)
                        VALUES(?,?,?,?,?,?,?,NULL,NULL) ON CONFLICT(issuer_cik) DO UPDATE SET
                        last_checked_at=excluded.last_checked_at,last_accession=excluded.last_accession,
                        etag=excluded.etag,older_file_index=excluded.older_file_index,
                        catchup_active=excluded.catchup_active,catchup_marker=excluded.catchup_marker,
                        retry_after=NULL,error_code=NULL""",
                        (cik, _z(now), accessions[0] if accessions else marker, meta.get("etag") or "",
                         older_index if catchup else 0, int(catchup), catchup_marker if catchup else None))
                    conn.commit()
            else:
                if prior.get('catchup_active') or not prior.get('last_checked_at'):
                    raise ValueError('sec_unexpected_not_modified')
                with get_db_connection() as conn:
                    conn.execute("UPDATE si_checkpoints SET last_checked_at=?,error_code=NULL WHERE issuer_cik=?",
                                 (_z(now), cik))
                    conn.commit()
        except QueueFull:
            errors.append("sec_filing_queue_capacity")
            # Partial recent/page ingestion is not a completed checkpoint.
            # Keep the prior accession/page and force an unconditional refetch
            # on its next fair turn; dedupe skips already retained accessions.
            with get_db_connection() as conn:
                checkpoint_marker = (prior.get('catchup_marker') if prior.get('catchup_active')
                                     else prior.get('last_accession'))
                conn.execute("""INSERT INTO si_checkpoints(issuer_cik,last_checked_at,catchup_active,catchup_marker)
                    VALUES(?,?,1,?) ON CONFLICT(issuer_cik) DO UPDATE SET
                    last_checked_at=excluded.last_checked_at,catchup_active=1,
                    catchup_marker=excluded.catchup_marker,
                    retry_after=NULL,error_code=NULL""", (cik, _z(now), checkpoint_marker))
                conn.commit()
        except Exception as exc:
            from retry_policy import DeferredProviderError
            delay = max(60, float(getattr(exc, "retry_after_seconds", 300))) if isinstance(exc, DeferredProviderError) else 300
            code = _discovery_error_code(exc)
            retry_at = _z(now + timedelta(seconds=delay))
            detail = dict(issuer_cik=cik, phase=phase, error_code=code,
                          attempted_at=_z(now), retry_after=retry_at)
            if isinstance(exc, DeferredProviderError):
                detail['http_status'] = exc.status
            failure_details.append(detail)
            with get_db_connection() as conn:
                conn.execute("""INSERT INTO si_checkpoints(issuer_cik,retry_after,error_code)
                    VALUES(?,?,?) ON CONFLICT(issuer_cik) DO UPDATE SET
                    retry_after=excluded.retry_after,error_code=excluded.error_code""",
                    (cik, retry_at, code))
                conn.commit()
            errors.append(code)
        finally:
            remaining -= allowance - budget[0]
    with get_db_connection() as conn:
        conn.execute("""INSERT INTO scanner_settings(key,value_json,updated_at)
            VALUES('si_discovery_offset',?,?) ON CONFLICT(key) DO UPDATE SET
            value_json=excluded.value_json,updated_at=excluded.updated_at""",
            (_json({"offset": (offset + checked) % len(ciks),
                    'last_cycle': {'at':_z(now), 'checked':checked, 'queued':queued,
                                   'failure_details':failure_details[:8]}}), _z(now)))
        conn.commit()
    return {"status": "degraded" if errors or fallback else "ok", "queued": queued,
            "universe_source": "revalidated_prior" if fallback else "index",
            "checked": checked, "issuer_count": len(ciks), "errors": list(dict.fromkeys(errors))[:5],
            "failure_details": failure_details[:8],
            "universe_snapshot_id": snapshot_id}


def _filing_evidence(job: dict, raw: bytes, at: datetime) -> tuple[dict, list[dict]]:
    form = job["form"]
    accession, cik = job["accession"], job["issuer_cik"]
    if form in BENEFICIAL_FORMS:
        from sec_activity_topics import parse_beneficial_ownership
        return {"kind": "beneficial_ownership", "accession": accession, "issuer_cik": cik,
                "source_url": job["source_url"], "document_sha256": hashlib.sha256(raw).hexdigest(),
                "holdings": parse_beneficial_ownership(raw, form, cik)}, []
    if form in {"4", "4/A"}:
        actual_url = job["source_url"]
        try:
            parsed = parse_form4(raw, accession, cik)
            if parsed["form"] != form:
                raise ValueError("ownership_form_invalid")
        except (ET.ParseError, ValueError) as exc:
            if isinstance(exc, ValueError) and str(exc) not in {
                    "issuer_cik_mismatch", "reporting_owner_missing", "ownership_form_invalid"}:
                raise
            # SEC may name its HTML wrapper as the primary document. Follow
            # only the official, same-accession index to locate its XML.
            index = _source_url(cik, accession, "index.json")
            listing, _ = fetch(index, _user_agent(), max_bytes=500_000)
            items = ((json.loads(listing).get("directory") or {}).get("item") or [])
            names = [str(item.get("name") or "") for item in items]
            xml_names = [name for name in names if re.fullmatch(r"[A-Za-z0-9_.-]{1,180}\.xml", name)
                         and name.lower() != "filingsummary.xml"][:5]
            parsed = None
            for xml_name in xml_names:
                candidate_url = _source_url(cik, accession, xml_name)
                candidate_raw, _ = fetch(candidate_url, _user_agent())
                try:
                    candidate = parse_form4(candidate_raw, accession, cik)
                    if candidate["form"] != form:
                        continue
                except (ET.ParseError, ValueError):
                    continue
                actual_url, raw, parsed = candidate_url, candidate_raw, candidate
                break
            if parsed is None:
                raise ValueError("ownership_xml_missing")
        return {"kind": "ownership", "source_url": actual_url,
                "document_sha256": hashlib.sha256(raw).hexdigest(),
                "issuer_cik": cik, "accession": accession,
                "period_of_report": parsed["period_of_report"],
                "owner_ciks": sorted(o["cik"] for o in parsed["owners"]),
                "securities": sorted({t["security"].lower() for t in parsed["transactions"]}),
                "transaction_count": len(parsed["transactions"]),
                "purchase_count": sum(t["category"] == "purchase" for t in parsed["transactions"]),
                "amendment": parsed["amendment"]}, parsed["transactions"]
    if form in {"10-Q", "10-Q/A", "10-K", "10-K/A"}:
        facts_raw, _ = fetch(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json",
                             _user_agent(), max_bytes=10_000_000)
        facts = json.loads(facts_raw)
        if str(facts.get("cik", "")).zfill(10) != cik:
            raise ValueError("xbrl_issuer_mismatch")
        from sec_activity_topics import reported_buyback
        buyback = reported_buyback(facts, job)
        return {"kind": "financial", "accession": accession, "issuer_cik": cik,
                "source_url": job["source_url"],
                "document_sha256": hashlib.sha256(raw).hexdigest(),
                "companyfacts_sha256": hashlib.sha256(facts_raw).hexdigest(),
                "comparisons": companyfacts_comparisons(facts, accession, job["accepted_at"]),
                **({"buyback_cash": buyback} if buyback else {})}, []
    if form in {"8-K", "8-K/A"}:
        excerpt = parse_8k_exhibit(raw)
        listing, _ = fetch(_source_url(cik, accession, "index.json"), _user_agent(), max_bytes=500_000)
        items = ((json.loads(listing).get("directory") or {}).get("item") or [])
        for item in items:
            name = str(item.get("name") or "")
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,180}\.(?:html?|txt)", name) and re.search(r"(?:ex|exhibit)[-_.]?99", name, re.I):
                exhibit, _ = fetch(_source_url(cik, accession, name), _user_agent(), max_bytes=1_000_000)
                other = parse_8k_exhibit(exhibit)
                excerpt["guidance_mentions"] = (excerpt["guidance_mentions"] + other["guidance_mentions"])[:3]
                excerpt["specific_guidance_updates"] = (
                    excerpt["specific_guidance_updates"] + other["specific_guidance_updates"])[:2]
                excerpt["exhibit_url"] = _source_url(cik, accession, name)
                excerpt["exhibit_sha256"] = hashlib.sha256(exhibit).hexdigest()
                break
        return {"kind": "current_report", "accession": accession, "issuer_cik": cik,
                "source_url": job["source_url"], "document_sha256": hashlib.sha256(raw).hexdigest(),
                **excerpt}, []
    raise ValueError("unsupported_form")


def _update_snapshots(cik: str, tickers: list[str], universe_snapshot_id: str,
                      at: datetime, conn) -> None:
    """Insert immutable decision data. Historical rows are never revised."""
    controls = research_controls()
    windows = controls["purchase_windows_days"]
    start = _z(at - timedelta(days=windows[-1]))
    filings = [dict(r) for r in conn.execute("""SELECT accession,form,accepted_at,processed_at,
            source_url,evidence_json FROM si_filing_jobs WHERE issuer_cik=? AND status='processed'
            AND superseded_by IS NULL AND accepted_at>=? AND processed_at<=?
            AND form NOT IN ('SCHEDULE 13D','SCHEDULE 13D/A','SCHEDULE 13G','SCHEDULE 13G/A')
            ORDER BY accepted_at DESC LIMIT 300""", (cik, start, _z(at)))]
    transactions = [dict(r) for r in conn.execute("""SELECT event_id,accession,transaction_key,
            category,body_json FROM si_transactions WHERE issuer_cik=? AND effective_available_at<=?
            ORDER BY effective_available_at DESC,event_id""",
            (cik, _z(at)))]
    by_accession = {r["accession"]: r for r in filings}
    unique_purchases: list[dict] = []
    for row in transactions:
        filing = by_accession.get(row["accession"])
        if not filing or row["category"] != "purchase":
            continue
        tx = json.loads(row["body_json"])
        try:
            if tx["transaction_at"] < (at - timedelta(days=windows[-1])).date().isoformat():
                continue
        except (KeyError, TypeError):
            continue
        owners = {o["cik"] for o in tx["owners"]}
        signature = (tx["transaction_at"], tx["security"].lower(), tx["shares"], tx["price"], tx["table"])
        # Joint owners reporting the same economic transaction form one
        # purchase group. Disjoint owners with identical terms remain distinct.
        if any(p["signature"] == signature and p["owners"] & owners for p in unique_purchases):
            continue
        unique_purchases.append({"event_id": row["event_id"], "at": tx["transaction_at"],
            "owners": owners, "signature": signature, "value": tx["value"],
            "accession": row["accession"], "policy_bucket": tx["purchase_policy_bucket"]})
    for ticker in tickers:
        fresh, evidence_ids, items = [], [], []
        insider_adjustment = 0.0
        filing_adjustment = 0.0
        scored_financial_periods = set()
        for filing in filings:
            accepted = _time(filing["accepted_at"])
            age_days = (at - accepted).total_seconds() / 86400
            evidence = json.loads(filing["evidence_json"])
            is_ownership = evidence.get("kind") == "ownership"
            eligible_age = 7 if is_ownership else 5
            if not 0 <= age_days <= eligible_age:
                continue
            if is_ownership:
                purchases = [tx for tx in unique_purchases if tx["accession"] == filing["accession"]]
                if not purchases:
                    continue
                owner_count = len(purchases)
                value = sum(tx["value"] or 0 for tx in purchases)
                # These weights are a bounded research hypothesis, not a
                # calibrated probability or proof of an investing edge.
                # P/acquired is verified, but absent execution detail is not
                # proof of an open-market discretionary purchase. Known
                # scheduled/private buys remain review evidence, not a bonus.
                contribution = min(.06, sum(controls["purchase_weight"] for tx in purchases
                    if tx["policy_bucket"] == "execution_character_unknown"))
                insider_adjustment += contribution
                evidence_ids.extend(tx["event_id"] for tx in purchases)
                items.append({"kind": "verified_purchase", "accession": filing["accession"],
                              "accepted_at": filing["accepted_at"], "source_url": filing["source_url"],
                              "owners": owner_count, "transactions": len(purchases),
                              "total_value": round(value, 2), "adjustment": contribution,
                              "policy_buckets": {bucket: sum(tx["policy_bucket"] == bucket for tx in purchases)
                                                 for bucket in ("execution_character_unknown", "scheduled_or_private")}})
            elif evidence.get("kind") == "financial":
                comparisons = [f for f in evidence.get("comparisons", [])
                               if f.get("reason") == "comparable_prior" and
                               (f.get("change_pct") is not None or f.get("change_pp") is not None)]
                # Opposing validated facts can cancel. Missing/custom tags
                # contribute zero and retain an explicit coverage reason.
                for fact in comparisons:
                    if fact["metric"] not in {"revenue", "operating_income", "operating_cash_flow"}:
                        continue
                    # Companyfacts can expose equivalent GAAP tags and both
                    # the original and amended filing for one fiscal period.
                    # The newest accepted fact wins; one metric/period gets
                    # at most one ranking contribution.
                    period_key = (fact["metric"], fact.get("start"), fact.get("end"), fact["unit"])
                    if period_key in scored_financial_periods:
                        continue
                    scored_financial_periods.add(period_key)
                    # A signed ratio with a negative denominator reverses its
                    # economic meaning; do not score it as improvement/decline.
                    if fact["previous"]["value"] <= 0:
                        continue
                    delta = (controls["financial_weight"] if fact["change_pct"] >= controls["material_change_pct"]
                             else -controls["financial_weight"] if fact["change_pct"] <= -controls["material_change_pct"] else 0)
                    filing_adjustment += delta
                    if delta:
                        evidence_ids.append(_hash(filing["accession"], fact["namespace"], fact["tag"], fact["end"]))
                material_comparisons = [fact for fact in comparisons
                    if (fact.get("change_pct") is not None and abs(fact["change_pct"]) >= controls["material_change_pct"])
                    or (fact.get("change_pp") is not None and abs(fact["change_pp"]) >= controls["material_margin_pp"])]
                if material_comparisons:
                    items.append({"kind": "comparable_financials", "accession": filing["accession"],
                                  "accepted_at": filing["accepted_at"], "source_url": filing["source_url"],
                                  "comparisons": material_comparisons[:12]})
            elif evidence.get("kind") == "current_report" and evidence.get("specific_guidance_updates"):
                # Text is evidence for AI review, not a fabricated numeric
                # change or automatic positive score.
                items.append({"kind": "specific_guidance_update", "accession": filing["accession"],
                              "accepted_at": filing["accepted_at"], "source_url": filing["source_url"],
                              "exhibit_url": evidence.get("exhibit_url"),
                              "quoted_excerpt": evidence["specific_guidance_updates"][:2]})
                evidence_ids.append(_hash(filing["accession"], "guidance_update"))
            if items and items[-1]["accession"] == filing["accession"]:
                fresh.append(filing)
        conflict = any(item["kind"] == "verified_purchase" for item in items) and any(
            fact.get("metric") in {"revenue", "operating_income", "operating_cash_flow"}
            and fact.get("previous") and fact["previous"]["value"] > 0
            and fact.get("change_pct") is not None and fact["change_pct"] <= -20
            for item in items if item["kind"] == "comparable_financials"
            for fact in item["comparisons"])
        adjustment = round(max(-controls["adjustment_cap"], min(controls["adjustment_cap"],
                               insider_adjustment + filing_adjustment)), 4)
        if conflict:
            adjustment = min(adjustment, -.02)
        status = "verified" if items else "unknown_no_fresh_structured_evidence"
        data_confidence = (.85 if any(item["kind"] != "specific_guidance_update" for item in items)
                           else .60 if items else 0.0)
        available = max((_time(f["processed_at"]) for f in fresh), default=at)
        expiry = min(_time(f["accepted_at"]) + timedelta(days=7 if f["form"].startswith("4") else 5)
                     for f in fresh) if fresh else at
        snapshot_id = _hash(POLICY, ticker, cik, universe_snapshot_id, _z(at), controls, items)
        payload = {"ticker": ticker, "issuer_cik": cik, "facts": items[:12],
                   "purchase_windows": {str(days): sum(tx["at"] >= (at-timedelta(days=days)).date().isoformat()
                                                 for tx in unique_purchases) for days in windows},
                   "purchase_window_details": {str(days): {
                       "transaction_groups": len(group),
                       "verified_value_sum": round(sum(tx["value"] for tx in group if tx["value"] is not None), 2),
                       "independent_buyer_groups": len(group)}
                       for days in windows
                       for group in [[tx for tx in unique_purchases if tx["at"] >=
                                      (at-timedelta(days=days)).date().isoformat()]]},
                   "coverage": status, "source": "SEC EDGAR structured filings",
                   "material_conflict": conflict,
                   "data_confidence": data_confidence, "policy_version": POLICY,
                   "research_controls": controls,
                   "components": {"insider": round(insider_adjustment, 4),
                                  "filing": round(filing_adjustment, 4)}}
        conn.execute("""INSERT INTO si_company_snapshots(id,ticker,issuer_cik,universe_snapshot_id,
                effective_available_at,created_at,expires_at,data_confidence,adjustment,status,
                evidence_json,evidence_ids_json,policy_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO NOTHING""",
                (snapshot_id, ticker, cik, universe_snapshot_id, _z(available), _z(at), _z(expiry),
                 data_confidence, adjustment, status, _json(payload), _json(evidence_ids), POLICY))


_PUBLIC_PRIMARY = ("revenue", "operating_income", "operating_cash_flow", "operating_margin")
_PUBLIC_BALANCES = ("cash", "current_debt", "long_term_debt")
_PUBLIC_METRICS = {"revenue": "הכנסות", "operating_income": "רווח תפעולי",
                   "operating_margin": "מרווח תפעולי", "operating_cash_flow": "תזרים מפעילות שוטפת",
                   "cash": "מזומן", "current_debt": "חוב שוטף", "long_term_debt": "חוב לטווח ארוך"}
_PUBLIC_MEANING = {
    "revenue": "הנתון מתאר את היקף ההכנסות שדווח לתקופה.",
    "operating_income": "הנתון מתאר את תוצאת הפעילות התפעולית בדיווח.",
    "operating_margin": "זהו שיעור הרווח התפעולי ביחס להכנסות.",
    "operating_cash_flow": "הנתון מתאר כסף שנוצר או שימש בפעילות, לא יתרת מזומן.",
    "cash": "זו יתרה לנקודת זמן, המוצגת לצד תזרים מאותה תקופה.",
    "current_debt": "זו יתרה לנקודת זמן, המוצגת לצד תזרים מאותה תקופה.",
    "long_term_debt": "זו יתרה לנקודת זמן, המוצגת לצד תזרים מאותה תקופה."}


def _public_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("public_period_unknown")
    return datetime.strptime(value, "%Y-%m-%d").date()


def _public_period_kind(fact):
    """Public grouping only; never changes the parser or decision evidence."""
    end = _public_date(fact.get("end"))
    if fact["metric"] in _PUBLIC_BALANCES:
        if fact.get("start") is not None:
            raise ValueError("public_balance_period_invalid")
        return "instant"
    days = (end - _public_date(fact.get("start"))).days
    # Keep quarter and annual comparisons distinct. Unsupported YTD durations
    # do not suppress a separately retained, valid quarter for the same metric.
    return "quarter" if 70 <= days <= 110 else "annual" if 350 <= days <= 380 else None


def _public_finite(value):
    try:
        return type(value) in (int, float) and __import__("math").isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _public_comparison_valid(fact):
    previous = fact.get("previous")
    concepts = {("us-gaap", tag): metric for tag, metric in FINANCIAL_TAGS.items()}
    concepts[("derived", "operating_income/revenue")] = "operating_margin"
    if (fact.get("reason") != "comparable_prior" or not isinstance(previous, dict)
            or not {"value", "start", "end"} <= set(previous)
            or not _public_finite(fact.get("value")) or not _public_finite(previous.get("value"))
            or concepts.get((fact.get("namespace"), fact.get("tag"))) != fact["metric"]):
        return False
    prior = dict(previous, tag=fact["tag"], namespace=fact["namespace"], unit=fact["unit"])
    if not _comparable(fact, prior):
        return False
    margin = fact["metric"] == "operating_margin"
    delta = fact.get("change_pp" if margin else "change_pct")
    if not _public_finite(delta) or (not margin and previous["value"] <= 0):
        return False  # No signed/zero-denominator growth claim.
    expected = fact["value"] - previous["value"] if margin else (fact["value"] / previous["value"] - 1) * 100
    # Parser-derived margins/changes are rounded to three decimals separately.
    return __import__("math").isclose(delta, expected, rel_tol=0, abs_tol=.002)


def _public_latest_material(job, comparisons):
    """Latest RETAINED metric/duration first, materiality second; max three later.

    A new non-material or uncomparable period must not revive an old positive
    comparison. Parser caps/order and all immutable trading snapshots stay as-is.
    """
    if not isinstance(comparisons, list) or len(comparisons) > 40:
        return {}
    groups, invalid_metrics = {}, set()
    for fact in comparisons:
        if not isinstance(fact, dict) or fact.get("metric") not in _PUBLIC_METRICS:
            continue
        metric = fact["metric"]
        try:
            if (fact.get("unit") != ("percent" if metric == "operating_margin" else "USD")
                    or fact.get("accession", job["accession"]) != job["accession"]):
                raise ValueError("public_basis_unknown")
            kind = _public_period_kind(fact)
            if job.get("accepted_at") and _public_date(fact["end"]) > _time(job["accepted_at"]).date():
                raise ValueError("public_future_period")
        except (ValueError, TypeError, KeyError):
            invalid_metrics.add(metric)
            continue
        if kind:
            groups.setdefault((metric, kind), []).append(fact)
    controls, material = research_controls(), {}
    for (metric, _kind), rows in groups.items():
        if metric in invalid_metrics:
            continue
        newest = max(row["end"] for row in rows)
        latest = [row for row in rows if row["end"] == newest]
        # An alias with missing prior evidence can still contradict the latest
        # current figure. Do not hide that ambiguity by filtering it first.
        if (any(not _public_finite(row.get("value")) for row in latest) or
                len({(row.get("start"), row["end"], row["value"]) for row in latest}) != 1):
            continue
        valid = [row for row in latest if _public_comparison_valid(row)]
        if not valid:
            continue
        # Equivalent GAAP tags do not generate duplicate copy. Conflicting
        # same-period values are unknown, not a largest-percentage tie-break.
        signatures = {(row.get("start"), row["end"], row["value"], row["previous"].get("start"),
                       row["previous"]["end"], row["previous"]["value"]) for row in valid}
        if len(signatures) != 1:
            continue
        fact = min(valid, key=lambda row: (row["namespace"], row["tag"]))
        delta = fact.get("change_pp") if metric == "operating_margin" else fact.get("change_pct")
        threshold = controls["material_margin_pp" if metric == "operating_margin" else "material_change_pct"]
        if abs(delta) >= threshold:
            old = material.get(metric)
            if old is None or (fact["end"], fact.get("start") or "") > (old["end"], old.get("start") or ""):
                material[metric] = fact
    return material


def _public_number(value):
    from decimal import Decimal
    text = format(Decimal(str(value)), ",f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _report_direction(material):
    """Compare only the primary metrics actually shown for matched periods."""
    selected = [material[key] for key in _PUBLIC_PRIMARY if key in material][:3]
    if len(selected) < 2:
        return None
    periods = {(r['start'], r['end'], r['previous']['start'], r['previous']['end']) for r in selected}
    if len(periods) != 1:
        return None
    changes = {r['value'] > r['previous']['value'] for r in selected}
    if any(r['value'] == r['previous']['value'] for r in selected):
        return None
    if len(changes) == 2:
        return 'report_mixed'
    return 'report_up' if True in changes else 'report_down'


def _public_financial_text(job, evidence):
    material = _public_latest_material(job, evidence.get("comparisons", []))
    selected = [material[key] for key in _PUBLIC_PRIMARY if key in material][:3]
    if not selected:
        return None
    cash_flow = next((row for row in selected if row["metric"] == "operating_cash_flow"), None)
    if cash_flow:
        for metric in _PUBLIC_BALANCES:
            balance = material.get(metric)
            if (balance and balance["end"] == cash_flow["end"] and
                    balance["previous"]["end"] == cash_flow["previous"]["end"] and len(selected) < 3):
                selected.append(balance)
    blocks = []
    for fact in selected:
        previous, metric = fact["previous"], fact["metric"]
        unit = "%" if metric == "operating_margin" else " USD"
        current_value, prior_value = _public_number(fact["value"])+unit, _public_number(previous["value"])+unit
        if metric in _PUBLIC_BALANCES:
            current_period = f"ליום {fact['end']}"
            prior_period = f"בהשוואה ליום {previous['end']}"
        else:
            current_period = f"תקופת הדיווח: {fact['start']} עד {fact['end']}"
            prior_period = f"תקופת ההשוואה: {previous['start']} עד {previous['end']}"
        delta = fact["change_pp"] if metric == "operating_margin" else fact["change_pct"]
        change_unit = " נקודות אחוז" if metric == "operating_margin" else "%"
        direction = "עלייה" if delta > 0 else "ירידה"
        blocks.append("\n".join((f"• {_PUBLIC_METRICS[metric]}",
            f"נוכחי: {current_value}", current_period,
            f"קודם: {prior_value}", prior_period,
            f"שינוי: {direction} של כ־{abs(delta):.1f}{change_unit}",
            _PUBLIC_MEANING[metric])))
    blocks.append("אלו נתונים חשבונאיים לתקופות שצוינו; הם אינם מסבירים לבדם את הגורם לשינוי ואינם תחזית או המלצת מסחר.")
    return "\n\n".join(blocks)


def _material_public_fact(job: dict, evidence: dict, conn) -> str | None:
    """A conservative factual summary, never an investment recommendation."""
    if evidence.get("kind") == "ownership":
        rows = [json.loads(row["body_json"]) for row in conn.execute(
            "SELECT body_json FROM si_transactions WHERE accession=? AND category='purchase'",
            (job["accession"],))]
        # Joint reporting owners and retry rows do not create independent buys.
        unique = []
        for tx in rows:
            owners = {str(owner["cik"]) for owner in tx.get("owners", [])}
            signature = (tx.get("transaction_at"), tx.get("security", "").lower(),
                         tx.get("shares"), tx.get("price"), tx.get("table"))
            if any(item["signature"] == signature and item["owners"] & owners for item in unique):
                continue
            unique.append({"signature": signature, "owners": owners, "tx": tx})
        eligible = [item for item in unique if item["tx"].get("purchase_policy_bucket") ==
                    "execution_character_unknown" and item["tx"].get("value") is not None]
        value = sum(item["tx"]["value"] for item in eligible)
        owner_groups = []
        for item in eligible:
            owners = item["owners"]
            overlaps = [group for group in owner_groups if group & owners]
            for group in overlaps:
                owner_groups.remove(group)
            owner_groups.append(owners | set().union(*overlaps))
        # Notification floor is intentionally stricter than decision evidence.
        # It is an uncalibrated anti-noise control, not an edge claim.
        if value < 1_000_000 and len(owner_groups) < 2:
            return None
        return ("בעלי עניין דיווחו על רכישת מניות רגילות. "
                "אופי הביצוע אינו מאומת כעסקה בשוק הפתוח; אין בכך לבדו המלצת קנייה.")
    if evidence.get("kind") != "financial":
        return None
    return _public_financial_text(job, evidence)


def _public_compact_usd(value) -> str:
    """Presentation only; preserve signs and mark lossy scaling as approximate."""
    from decimal import Decimal, ROUND_HALF_UP, localcontext
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError('public_nonfinite_amount')
    if amount.is_zero(): amount = abs(amount)
    units = ((Decimal('1000000000'), 'מיליארד דולר'),
             (Decimal('1000000'), 'מיליון דולר'),
             (Decimal('1000'), 'אלף דולר'), (Decimal('1'), 'דולר'))
    index = next(i for i, (scale, _) in enumerate(units) if abs(amount) >= scale or scale == 1)
    with localcontext() as context:
        context.prec = max(32, len(amount.as_tuple().digits) + abs(amount.adjusted()) + 12)
        scale, label = units[index]
        shown = (amount / scale).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) if scale > 1 else amount
        if abs(shown) >= 1000 and 0 < index < 3:
            scale, label = units[index-1]
            shown = (amount / scale).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        approximate = shown * scale != amount
        number = format(shown, 'f')
        if '.' in number: number = number.rstrip('0').rstrip('.')
    return ('כ־' if approximate else '') + number + ' ' + label


def _company_report_text(text: str) -> str:
    """Separated expectations/results with compact display of retained amounts.

    Repeated identical period labels are shared above the metrics. Mixed periods
    remain attached to each metric; fiscal quarter numbers are never guessed.
    """
    blocks = text.split('\n\n')
    facts = [block.splitlines() for block in blocks if block.startswith('• ')]
    periods = [tuple(line for line in lines if line.startswith(
        ('תקופת הדיווח:', 'תקופת ההשוואה:', 'ליום ', 'בהשוואה ליום '))) for lines in facts]
    shared = bool(periods and periods[0] and all(p == periods[0] for p in periods))
    output = ['\n'.join(periods[0])] if shared else []
    # This SEC comparison producer has no analyst-consensus input. Prior-year
    # values are actual results, never estimates. Do not invent EPS or surprise.
    from operation_mode import news_only
    compact_notice = news_only()
    if not compact_notice:
        output.append('🔮 ציפיות האנליסטים\nלא זמין')
    output.append('📋 התוצאות בפועל')
    meanings = set(_PUBLIC_MEANING.values())
    for lines in facts:
        kept = [line for line in lines if line not in meanings and
                not (shared and line in periods[0])]
        compact = re.sub(r'([-+]?\d[\d,]*(?:\.\d+)?) USD',
            lambda match: _public_compact_usd(match[1].replace(',', '')), '\n'.join(kept))
        compact = compact.replace('נוכחי:', 'בפועל:').replace('קודם:', 'בתקופה המקבילה:')
        if compact_notice:
            compact = re.sub(r'\nשינוי: ', ' · ', compact)
        output.append(compact)
    return '\n\n'.join(output)


def _enqueue_material_public_alert(job: dict, evidence: dict, at: datetime, conn) -> bool:
    """Queue only fresh, material, verified SEC facts in paper mode.

    Off/shadow, an unset topic or an unset cutover cannot publish. This runs in
    the same transaction as the processed filing and uses the existing outbox.
    """
    from telegram_topics import thread_id_for_event
    event_type = 'company_report' if evidence.get('kind') == 'financial' else 'sec_intelligence'
    if (mode() != "paper" or killed() or
            os.getenv("STOCK_SCANNER_TELEGRAM_ENABLED", "false").lower() != "true" or
            thread_id_for_event(event_type) is None):
        return False
    boundary = os.getenv("SEC_INTELLIGENCE_PUBLIC_NOT_BEFORE", "").strip()
    if not boundary:
        return False
    try:
        accepted, cutover = _time(job["accepted_at"]), _time(boundary)
        age_limit = min(24, max(1, int(os.getenv("SEC_INTELLIGENCE_PUBLIC_MAX_AGE_HOURS", "6"))))
    except (ValueError, TypeError):
        return False
    if accepted < cutover or not 0 <= (at-accepted).total_seconds() <= age_limit*3600:
        return False
    fact = _material_public_fact(job, evidence, conn)
    if not fact:
        return False
    if event_type == 'company_report':
        fact = _company_report_text(fact)
        from operation_mode import news_only
        if news_only() and not job["form"].endswith("/A"):
            periods = set(re.findall(r'(?m)^תקופת הדיווח: (\d{4}-\d{2}-\d{2} עד \d{4}-\d{2}-\d{2})$', fact))
            if periods:
                peers = conn.execute("""SELECT o.message FROM si_filing_jobs j
                    JOIN scanner_telegram_outbox o ON o.dedupe_key='sec-intelligence:' || j.accession
                    WHERE j.issuer_cik=? AND j.form=? AND j.accession<>?
                      AND j.accepted_at>=? AND o.status IN ('pending','sending','sent')
                    ORDER BY j.accepted_at DESC LIMIT 12""",
                    (job["issuer_cik"], job["form"], job["accession"], _z(accepted-timedelta(days=45))))
                if any(periods <= set(re.findall(
                        r'(?m)^תקופת הדיווח: (\d{4}-\d{2}-\d{2} עד \d{4}-\d{2}-\d{2})$', peer['message']))
                       for peer in peers):
                    return False
    from zoneinfo import ZoneInfo
    from scanner_engine import enqueue_telegram
    tickers = json.loads(job["tickers_json"])
    if not tickers:
        return False
    universe_row = conn.execute("SELECT members_json FROM si_universe_snapshots WHERE id=?",
                                (job["universe_snapshot_id"],)).fetchone()
    members = json.loads(universe_row["members_json"]) if universe_row else {}
    if any((members.get(ticker) or {}).get("issuer_cik") != job["issuer_cik"] for ticker in tickers):
        return False
    company = str(members[tickers[0]]["company"])[:180]
    local_time = accepted.astimezone(ZoneInfo("Asia/Jerusalem")).strftime("%d/%m/%Y %H:%M")
    correction = " — תיקון לדיווח קודם" if job["form"].endswith("/A") else ""
    heading = '📊 תוצאות פעילות החברה' if event_type == 'company_report' else '📑 דיווח SEC מהותי'
    message = (f"{heading}{correction}\n\n"
               f"חברה: {company}\nסימול: {', '.join(tickers[:3])}\n\n{fact}\n\n"
               f"נקלט ב־SEC: {local_time} (שעון ישראל)")
    from news_notice_importance import SEC_IMPORTANCE, add_importance
    priority = SEC_IMPORTANCE[event_type]
    if event_type == 'company_report':
        # These metric/change lines came from the structured SEC comparison.
        lines = next((block.splitlines() for block in fact.split('\n\n') if block.startswith('• ')), [])
        change = next((line.removeprefix('שינוי: ') for line in lines if line.startswith('שינוי: ')), '')
        if change:
            priority = f'חשיבות בינונית · {lines[0][2:]} — {change} מול התקופה המקבילה'
    message = add_importance(message, priority)
    if event_type == 'company_report' and not correction:
        from telegram_topics import stock_impact_enabled, with_stock_impact
        if stock_impact_enabled() and news_only():
            direction = _report_direction(_public_latest_material(job, evidence.get('comparisons', [])))
            if direction:
                message = with_stock_impact(message, direction)
    return enqueue_telegram(conn.cursor(), f"sec-intelligence:{job['accession']}",
                            # Keep the durable event contract readable by the
                            # existing recovery/rollback binary. Dispatch derives
                            # the dedicated destination from retained evidence.
                            'sec_intelligence', message, published_at=job["accepted_at"])


def process_jobs(now: datetime | None = None, limit: int = 2) -> dict:
    research_controls()  # A config error must not mark a valid filing unsupported.
    now = now or datetime.now(timezone.utc)
    with get_db_connection() as conn:
        cursor = conn.execute("SELECT value_json FROM scanner_settings WHERE key='si_processing_cursor'").fetchone()
        last_issuer = json.loads(cursor['value_json']).get('last_issuer', '') if cursor else ''
        jobs = [dict(r) for r in conn.execute("""WITH due AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY issuer_cik ORDER BY first_seen_at,accession) AS issuer_rank
            FROM si_filing_jobs WHERE (status IN ('queued','retry') OR
                (status='unsupported' AND error_code='ValueError'
                 AND (parser_version IS NULL OR parser_version='sec-structured-v1')
                 AND (form IN ('10-Q','10-Q/A','10-K','10-K/A') OR
                      (form IN ('4','4/A') AND primary_document LIKE 'xsl%/%.xml'))))
            AND (next_attempt_at IS NULL OR next_attempt_at<=?))
            SELECT * FROM due ORDER BY issuer_rank,
                CASE WHEN issuer_cik>? THEN 0 ELSE 1 END,issuer_cik,first_seen_at,accession LIMIT ?""",
            (_z(now), last_issuer, min(max(limit, 1), 4)))]
    processed, failures = 0, []
    for job in jobs:
        try:
            source_url = _document_url(job)
            # Financial primary documents are hashed, not parsed as unbounded
            # HTML. Use the same bounded ceiling as their structured XBRL;
            # ownership XML and current reports retain their existing limits.
            max_bytes = 10_000_000 if job['form'] in {'10-Q','10-Q/A','10-K','10-K/A'} else 2_000_000
            raw, _ = fetch(source_url, _user_agent(), max_bytes=max_bytes)
            evidence, transactions = _filing_evidence(dict(job, source_url=source_url), raw, now)
            processed_at = datetime.now(timezone.utc)
            with get_db_connection() as conn:
                updated = conn.execute("""UPDATE si_filing_jobs SET status='processed',attempts=attempts+1,
                    document_sha256=?,parser_version=?,processed_at=?,error_code=NULL,evidence_json=?
                    WHERE accession=? AND status=? AND attempts=?""",
                    (evidence["document_sha256"], PARSER, _z(processed_at), _json(evidence),
                     job['accession'], job['status'], job['attempts']))
                if updated.rowcount != 1:
                    continue
                for tx in transactions:
                    conn.execute("""INSERT INTO si_transactions(event_id,accession,issuer_cik,transaction_key,
                        transaction_at,owners_json,category,body_json,effective_available_at)
                        VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING""",
                        (tx["event_id"], job["accession"], job["issuer_cik"], tx["transaction_key"],
                         tx["transaction_at"], _json(tx["owners"]), tx["category"], _json(tx), _z(processed_at)))
                if job["form"] == "4/A":
                    # SEC does not provide a universal parent accession in 4/A.
                    # Only one original with the same report period, owner set,
                    # security set and transaction count may be superseded.
                    originals = conn.execute("""SELECT accession,evidence_json FROM si_filing_jobs
                        WHERE issuer_cik=? AND form='4' AND accepted_at<=? AND status='processed'
                        AND superseded_by IS NULL""", (job["issuer_cik"], job["accepted_at"])).fetchall()
                    signature = tuple(evidence.get(key) for key in ("period_of_report", "transaction_count"))
                    matches = []
                    for old in originals:
                        prior = json.loads(old["evidence_json"])
                        if (signature == tuple(prior.get(key) for key in ("period_of_report", "transaction_count"))
                                and evidence.get("owner_ciks") == prior.get("owner_ciks")
                                and evidence.get("securities") == prior.get("securities")
                                and signature[0] and signature[1]):
                            matches.append(old["accession"])
                    if len(matches) == 1:
                        conn.execute("UPDATE si_filing_jobs SET superseded_by=? WHERE accession=?",
                                     (job["accession"], matches[0]))
                        for tx in transactions:
                            if tx["category"] == "amendment_unlinked":
                                tx["category"] = "purchase"
                                conn.execute("UPDATE si_transactions SET category=?,body_json=? WHERE event_id=?",
                                             ("purchase", _json(tx), tx["event_id"]))
                from sec_activity_topics import destination, enqueue
                if job['form'] not in BENEFICIAL_FORMS:
                    _update_snapshots(job["issuer_cik"], json.loads(job["tickers_json"]),
                                      job["universe_snapshot_id"], processed_at, conn)
                enqueue(job, evidence, transactions, processed_at, conn)
                ownership_routed = evidence.get('kind') == 'ownership' and job['form'] == '4' and destination(
                    'ownership_activity', job['accepted_at'], processed_at) is not None
                if not ownership_routed and job['form'] not in BENEFICIAL_FORMS:
                    _enqueue_material_public_alert(job, evidence, processed_at, conn)
                _advance_processing_cursor(conn, job['issuer_cik'], now)
                conn.commit()
            processed += 1
        except Exception as exc:
            from retry_policy import DeferredProviderError
            transient = isinstance(exc, (DeferredProviderError, TimeoutError, ConnectionError,
                                         requests.exceptions.Timeout, requests.exceptions.ConnectionError))
            status = "retry" if transient and job["attempts"] < 5 else "unsupported"
            delay = min(3600, 60 * 2 ** min(job["attempts"], 5))
            if isinstance(exc, DeferredProviderError):
                delay = max(delay, exc.retry_after_seconds)
            with get_db_connection() as conn:
                conn.execute("""UPDATE si_filing_jobs SET status=?,attempts=attempts+1,
                    next_attempt_at=?,error_code=?,parser_version=?
                    WHERE accession=? AND status=? AND attempts=?""",
                    (status, _z(now + timedelta(seconds=delay)) if status == "retry" else None,
                     _processing_error_code(exc), PARSER, job['accession'], job['status'], job['attempts']))
                _advance_processing_cursor(conn, job['issuer_cik'], now)
                conn.commit()
            failures.append(_processing_error_code(exc))
    return {"processed": processed, "failed": len(failures), "errors": failures[:4]}


def _advance_processing_cursor(conn, issuer: str, at: datetime) -> None:
    # Commit with the attempt, so restart neither starves other issuers nor
    # changes facts/filing timestamps. No extra worker or schema is required.
    conn.execute("""INSERT INTO scanner_settings(key,value_json,updated_at)
        VALUES('si_processing_cursor',?,?) ON CONFLICT(key) DO UPDATE SET
        value_json=excluded.value_json,updated_at=excluded.updated_at""",
        (_json({'last_issuer': issuer}), _z(at)))


def snapshots_for(candidates: list[dict], decided_at: datetime) -> dict[str, dict]:
    """One read-only, time-fenced lookup for the whole technical universe."""
    if not candidates:
        return {}
    tickers = sorted({r["ticker"] for r in candidates})
    placeholders = ",".join("?" for _ in tickers)
    with get_db_connection() as conn:
        if os.getenv("AI_TRADER_CLOUD") == "true":
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            conn.execute("SET LOCAL statement_timeout='8s'")
        latest = conn.execute("SELECT id,members_json FROM si_universe_snapshots WHERE observed_at<=? ORDER BY observed_at DESC,id DESC LIMIT 1",
                              (_z(decided_at),)).fetchone()
        if not latest:
            return {}
        membership = json.loads(latest["members_json"])
        # Resolve the latest state before checking its eligibility. A later
        # correction/unknown/expired state must not revive an older positive
        # snapshot. Partitioning also bounds results to one row per ticker,
        # without letting a busy issuer crowd another company out of the read.
        rows = conn.execute(f"""WITH available AS (
            SELECT id,ticker,issuer_cik,effective_available_at,created_at,
                expires_at,data_confidence,adjustment,status,evidence_json,evidence_ids_json,policy_version,
                ROW_NUMBER() OVER (PARTITION BY ticker
                    ORDER BY created_at DESC,effective_available_at DESC,id DESC) snapshot_rank
            FROM si_company_snapshots WHERE ticker IN ({placeholders})
                AND effective_available_at<=? AND created_at<=?)
            SELECT id,ticker,issuer_cik,effective_available_at,created_at,
                expires_at,data_confidence,adjustment,status,evidence_json,evidence_ids_json,policy_version
            FROM available WHERE snapshot_rank=1 ORDER BY ticker""",
            (*tickers, _z(decided_at), _z(decided_at))).fetchall()
    result = {}
    for raw in rows:
        row = dict(raw)
        ticker = row["ticker"]
        if row["status"] != "verified" or _time(row["expires_at"]) < decided_at:
            continue
        if (membership.get(ticker) or {}).get("issuer_cik") != row["issuer_cik"]:
            continue
        row["evidence"] = json.loads(row.pop("evidence_json"))
        row["evidence_ids"] = json.loads(row.pop("evidence_ids_json"))
        result[ticker] = row
    return result


def decorate(candidates: list[dict], at: datetime | None = None, *, snapshots=None) -> list[dict]:
    """No network, AI, news or trading writes on the scan path."""
    at = at or datetime.now(timezone.utc)
    snapshots = snapshots if snapshots is not None else snapshots_for(candidates, at)
    output = []
    for candidate in candidates:
        row = dict(candidate)
        snapshot = snapshots.get(row["ticker"])
        baseline = round(float(row["technical_score"]) / 7, 4)
        adjustment = float(snapshot["adjustment"]) if snapshot and row.get("technical_direction") == "BUY" else 0.0
        row.update(baseline_rank_score=baseline, sec_adjustment=adjustment,
                   insider_adjustment=float(snapshot["evidence"].get("components", {}).get("insider", 0)) if snapshot else 0.0,
                   filing_adjustment=float(snapshot["evidence"].get("components", {}).get("filing", 0)) if snapshot else 0.0,
                   enhanced_rank_score=round(baseline+adjustment, 4),
                   sec_snapshot_id=snapshot["id"] if snapshot else None,
                   sec_evidence_ids=snapshot["evidence_ids"] if snapshot else [],
                   sec_coverage="verified" if snapshot else "unknown_or_unavailable")
        if snapshot:
            row["sec_intelligence"] = dict(snapshot["evidence"],
                                           snapshot_id=snapshot["id"],
                                           effective_available_at=snapshot["effective_available_at"],
                                           expires_at=snapshot["expires_at"],
                                           adjustment=adjustment)
        output.append(row)
    return output


def current_evidence(candidate: dict, decided_at: datetime, max_age_hours: int) -> list[dict]:
    """Fresh official facts are an alternative to Yahoo, never synthetic Yahoo."""
    sec = candidate.get("sec_intelligence") or {}
    if sec.get("coverage") != "verified" or _time(sec["effective_available_at"]) > decided_at:
        return []
    result = []
    for item in sec.get("facts", [])[:5]:
        if item["kind"] not in {"verified_purchase", "comparable_financials", "specific_guidance_update"}:
            continue
        accepted = _time(item["accepted_at"])
        age_hours = (decided_at - accepted).total_seconds() / 3600
        if not 0 <= age_hours <= max_age_hours:
            continue
        result.append({"title": f"{candidate['company']} — SEC {item['kind'].replace('_', ' ')}",
                       "publisher": "U.S. Securities and Exchange Commission", "url": item["source_url"],
                       "published_at": item["accepted_at"], "age_hours": round(age_hours, 2),
                       "relevance": 0.0, "sec_evidence_route": True,
                       "sec_snapshot_id": sec["snapshot_id"], "accession": item["accession"],
                       "source_excerpt": (item.get("quoted_excerpt") or [""])[0][:400]
                                         if item["kind"] == "specific_guidance_update"
                                         else "Verified structured SEC facts; see sec_intelligence snapshot.",
                       "provenance": [{"ingestion_provider": "sec_intelligence",
                                       "original_url": item["source_url"], "published_at": item["accepted_at"]}]})
    return result


def persist_decisions(scan_id: str, rows: list[dict], selected: set[str],
                      at: datetime, current_mode: str, reasons: dict[str, str] | None = None,
                      shortlist_limit: int = 25) -> None:
    if current_mode == "off":
        return
    with get_db_connection() as conn:
        for row in rows:
            reason = (reasons or {}).get(row["ticker"])
            if reason is None and row["ticker"] not in selected:
                reason = "not_selected_for_review"
            conn.execute("""INSERT INTO si_decisions(scan_id,ticker,mode,baseline_rank_score,
                sec_adjustment,insider_adjustment,filing_adjustment,enhanced_rank_score,
                sec_snapshot_id,review_baseline_score,review_enhanced_score,
                evidence_ids_json,rejection_reason,shortlist_limit,decided_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(scan_id,ticker,mode) DO NOTHING""",
                (scan_id, row["ticker"], current_mode, row["baseline_rank_score"],
                 row["sec_adjustment"], row.get("insider_adjustment", 0), row.get("filing_adjustment", 0),
                 row["enhanced_rank_score"], row["sec_snapshot_id"],
                 row.get("review_baseline_score"), row.get("review_enhanced_score"),
                 _json(row["sec_evidence_ids"]), reason, shortlist_limit, _z(at)))
        conn.commit()


def coverage_status() -> dict:
    with get_db_connection() as conn:
        snapshot = conn.execute("SELECT observed_at,members_json FROM si_universe_snapshots ORDER BY observed_at DESC LIMIT 1").fetchone()
        pending = conn.execute("SELECT count(*) n FROM si_filing_jobs WHERE status IN ('queued','retry')").fetchone()["n"]
        errors = conn.execute("SELECT count(*) n FROM si_checkpoints WHERE error_code IS NOT NULL").fetchone()["n"]
        unsupported = conn.execute("SELECT count(*) n FROM si_filing_jobs WHERE status='unsupported'").fetchone()["n"]
        retrying = conn.execute("SELECT count(*) n FROM si_filing_jobs WHERE status='retry'").fetchone()["n"]
        last = conn.execute("SELECT MAX(processed_at) at FROM si_filing_jobs WHERE status='processed'").fetchone()["at"]
        influenced = conn.execute("SELECT count(*) n FROM si_decisions WHERE sec_adjustment!=0").fetchone()["n"]
        alert_rows = conn.execute("""SELECT status,COUNT(*) n FROM scanner_telegram_outbox
            WHERE event_type='sec_intelligence' GROUP BY status""").fetchall()
        checkpoints = {r['issuer_cik']: dict(r) for r in conn.execute(
            'SELECT issuer_cik,last_checked_at,catchup_active,error_code,retry_after FROM si_checkpoints')}
        oldest_pending = conn.execute("SELECT MIN(first_seen_at) at FROM si_filing_jobs WHERE status IN ('queued','retry')").fetchone()['at']
        discovery = conn.execute("SELECT value_json FROM scanner_settings WHERE key='si_discovery_offset'").fetchone()
    members = json.loads(snapshot["members_json"]) if snapshot else {}
    issuers = {v['issuer_cik'] for v in members.values() if v['mapping']=='verified'}
    try:
        last_cycle = json.loads(discovery['value_json']).get('last_cycle', {}) if discovery else {}
    except (TypeError, ValueError, AttributeError):
        last_cycle = {}
    # Only our small safe diagnostic vocabulary; never expose arbitrary old text.
    diagnostic_errors = []
    for cik in sorted(issuers):
        cp = checkpoints.get(cik, {})
        if cp.get('error_code'):
            code = cp['error_code']
            safe = _discovery_error_code(ValueError(code))
            diagnostic_errors.append(dict(issuer_cik=cik, error_code=code if code in {'ValueError','JSONDecodeError','TypeError','RuntimeError','HTTPError','Timeout','ConnectionError','DeferredProviderError','unknown_discovery_error'} else safe,
                retry_after=cp.get('retry_after'), last_successful_check_at=cp.get('last_checked_at')))
    failure_details = []
    phases = {'recent_fetch','recent_metadata','queue_recent','continuation_metadata',
              'continuation_fetch','queue_continuation'}
    cycle_failures = last_cycle.get('failure_details', []) if isinstance(last_cycle, dict) else []
    cycle_failures = cycle_failures if isinstance(cycle_failures, list) else []
    for item in cycle_failures[:8]:
        if not isinstance(item, dict) or item.get('issuer_cik') not in issuers or item.get('phase') not in phases:
            continue
        code = item.get('error_code')
        if not isinstance(code, str):
            continue
        safe_code = code if code in {'ValueError','JSONDecodeError','TypeError','RuntimeError','HTTPError','Timeout','ConnectionError','DeferredProviderError','unknown_discovery_error'} else _discovery_error_code(ValueError(code))
        detail = dict(issuer_cik=item['issuer_cik'], phase=item['phase'], error_code=safe_code)
        for key in ('attempted_at','retry_after'):
            try:
                detail[key] = _z(_time(item.get(key)))
            except (TypeError, ValueError, AttributeError):
                detail[key] = None
        if item.get('http_status') in {403,429,500,502,503,504}:
            detail['http_status'] = item['http_status']
        failure_details.append(detail)
    try:
        cycle_at = _z(_time(last_cycle.get('at'))) if isinstance(last_cycle, dict) else None
    except (TypeError, ValueError, AttributeError):
        cycle_at = None
    return {"mode": mode(), "kill_switch": killed(), "universe_count": len(members),
            "mapped_count": sum(v["mapping"] == "verified" for v in members.values()),
            "universe_issuers": len(issuers),
            "checkpointed_issuers": sum(bool(checkpoints.get(cik,{}).get('last_checked_at')) for cik in issuers),
            "completed_issuer_checkpoints": sum(bool(checkpoints.get(cik,{}).get('last_checked_at')) and
                not checkpoints[cik]['catchup_active'] for cik in issuers),
            "universe_observed_at": snapshot["observed_at"] if snapshot else None,
            "pending_filings": pending, "retrying_filings": retrying,
            "unsupported_filings": unsupported, "mapping_or_provider_errors": errors,
            "oldest_pending_seen_at": oldest_pending,
            "discovery_last_cycle_at": cycle_at,
            "discovery_failure_details": failure_details,
            "checkpoint_errors": diagnostic_errors[:10],
            "checkpoint_error_details_clipped": len(diagnostic_errors)>10,
            "last_processed_at": last, "influenced_decisions": influenced,
            "public_sec_alerts": {row["status"]: row["n"] for row in alert_rows},
            "request_limit_per_second": 2, "policy_version": POLICY}
