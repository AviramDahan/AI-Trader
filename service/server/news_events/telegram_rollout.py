"""Inactive preflight for the first canonical receipt-journal cutover.

No activation, configuration reads, queue writes or image probing. The release
controller must supply fresh, independently verified image pins and matching
binary probe results under its deployment lock. These checks alone cannot
attest an image, stop old processes, or authorize a send.
"""
import re
from datetime import datetime

from .control import NEWS_TYPES


RESERVED = frozenset({"cn1_ready", "cn1_claimed", "cn1_armed", "cn1_retry429", "cn1_unknown"})
_ROUTES = {"market_news": "market_news", "portfolio_watchlist": "position_news",
           "important_stock_news": "stock_news"}
_PROTOCOL = {"candidate": "canonical_dispatch_v1", "rollback": "canonical_hold_v1"}


class UnsafeCutover(RuntimeError):
    pass


def journal_lane(row, link, *, epoch):
    """Recognize reserved ownership, NOT eligibility to claim, send or retry."""
    if not isinstance(row, dict) or not isinstance(link, dict):
        return False
    key, status = row.get("dedupe_key"), row.get("status")
    topic = link.get("topic")
    if (type(status) is not str or status not in RESERVED
            or type(key) is not str or not key.startswith("canonical:")
            or link.get("dedupe_key") != key
            or type(topic) is not str or topic not in _ROUTES
            or row.get("event_type") != _ROUTES[topic]
            or type(epoch) is not int or epoch <= 0
            or type(link.get("epoch")) is not int or link["epoch"] != epoch):
        return False
    event, version = link.get("event_id"), link.get("version")
    if (type(event) is not str or not event or ":" in event
            or type(version) is not str or not version or ":" in version):
        return False
    # General keys encode evidence, time and destination. Membership of the
    # exact recomputed key must still be checked at admission, not inferred here.
    return (key == f"canonical:{event}:{version}:{topic}"
            or re.fullmatch("canonical:general-v1:[a-f0-9]{64}", key) is not None)


def require_image_pairs(pins, probes):
    """Both proposed roles must match each pin; rollback must understand hold."""
    if any(type(d) is not dict or set(d) != set(_PROTOCOL) for d in (pins, probes)):
        raise UnsafeCutover("incomplete_image_evidence")
    for slot, protocol in _PROTOCOL.items():
        pin, pair = pins[slot], probes[slot]
        if (type(pin) is not dict or set(pin) != {"build_sha", "config_digest"}
                or type(pin["build_sha"]) is not str or not re.fullmatch("[a-f0-9]{40}", pin["build_sha"])
                or type(pin["config_digest"]) is not str
                or not re.fullmatch("sha256:[a-f0-9]{64}", pin["config_digest"])):
            raise UnsafeCutover("immutable_image_pin_required")
        if type(pair) is not dict or set(pair) != {"scanner", "telegram"}:
            raise UnsafeCutover("incomplete_role_evidence")
        for role, observed in pair.items():
            if type(observed) is not dict or observed != {**pin, "role": role, "protocol": protocol}:
                raise UnsafeCutover("mixed_or_incompatible_workers")
    if pins["candidate"]["config_digest"] == pins["rollback"]["config_digest"]:
        raise UnsafeCutover("distinct_hold_bridge_required")


def require_initial_cutover(c, *, epoch, pins, probes):
    """Check a fresh, drained transition in the caller's dedicated PG transaction.

    Success is valid only while this transaction and the release lock are held.
    Reject an existing journal instead of treating a downgrade or restart as
    first activation. This helper never repairs or enrolls historical rows.
    """
    from cloud_runtime import ROLE_KEYS

    require_image_pairs(pins, probes)
    if getattr(c, "_backend", None) != "postgres" or c.autocommit is not False:
        raise UnsafeCutover("dedicated_postgres_transaction_required")
    for role in ("scanner", "telegram"):
        row = c.execute("SELECT pg_try_advisory_xact_lock(719322,?) AS locked",
                        (ROLE_KEYS[role],)).fetchone()
        if not row or row["locked"] is not True:
            raise UnsafeCutover("stop_scanner_and_telegram")
    control = c.execute("SELECT mode,epoch,not_before FROM ne_control WHERE id=1 FOR UPDATE").fetchone()
    if (not control or control["mode"] != "canonical" or type(epoch) is not int
            or epoch <= 0 or control["epoch"] != epoch):
        raise UnsafeCutover("canonical_epoch_mismatch")
    try:
        boundary = datetime.fromisoformat(control["not_before"])
    except (TypeError, ValueError):
        raise UnsafeCutover("invalid_cutover_boundary") from None
    if boundary.utcoffset() is None:
        raise UnsafeCutover("invalid_cutover_boundary")

    if c.execute("""SELECT 1 FROM scanner_settings
            WHERE key='canonical_dispatch_protocol'
               OR left(key,19)='canonical_dispatch_' LIMIT 1""").fetchone():
        raise UnsafeCutover("existing_protocol_requires_reconciliation")

    # The old dispatcher can take ANY generic pending/retry row and recycle a
    # stale sending row. Never infer non-delivery from a zero attempt count.
    kinds = sorted(NEWS_TYPES)
    if c.execute(f"""SELECT 1 FROM scanner_telegram_outbox
            WHERE left(status,4)='cn1_'
               OR (event_type IN ({','.join('?' for _ in kinds)}) AND status='sending')
               OR (dedupe_key LIKE 'canonical:%' AND NOT (
                       (status='sent' AND attempts>0 AND coalesce(sent_at,'')<>'')
                    OR (status IN ('cancelled','disabled') AND attempts=0 AND sent_at IS NULL)))
            LIMIT 1""", tuple(kinds)).fetchone():
        raise UnsafeCutover("unresolved_outbox_requires_reconciliation")
