"""Dormant orchestration for ONE preclaimed canonical Telegram intent.

No settings, transport, claim creation, retry, rollout or dispatch-loop hookup.
The caller must supply independent, commit-on-success Store transactions and
an admission policy that revalidates the frozen message and numeric destination.
An armed row alone is never permission to call the sender, even on restart.
"""
from datetime import timezone

from .model import fingerprint
from .telegram_journal import Claim, FenceLost, arm, expire_armed, record_response, require_armed
from .telegram_receipt import Outcome
from .telegram_rollout import journal_lane


_HOLD = '{"reason":"delivery_unknown_manual_review","terminal":true}'
_RESULTS = {
    "ack": ("sent", None),
    "unknown": ("cn1_unknown", _HOLD),
    "rejected": ("failed", "canonical_rejected"),
    "rate_limited": ("failed", "canonical_rate_limited"),
}


def _locked(c, claim, expected):
    lock = " FOR UPDATE" if getattr(c, "_backend", None) == "postgres" else ""
    control = c.execute("SELECT mode,epoch FROM ne_control WHERE id=1" + lock).fetchone()
    row = c.execute("SELECT * FROM scanner_telegram_outbox WHERE id=?" + lock, (claim.row_id,)).fetchone()
    if (not control or control["mode"] != "canonical" or control["epoch"] != claim.epoch
            or not row or row["status"] != expected or row["sent_at"] is not None
            or row["attempts"] != claim.attempt - int(expected == "cn1_claimed")
            or row["last_error"] != (_HOLD if expected == "cn1_armed" else None)
            or row["next_attempt_at"] != claim.deadline.astimezone(timezone.utc).isoformat()
            or type(row["message"]) is not str or not row["message"].strip()):
        raise FenceLost("outbox_binding_changed")
    link = c.execute("""SELECT dedupe_key,event_id,version,topic,epoch FROM ne_outbox
        WHERE dedupe_key=?""" + lock, (row["dedupe_key"],)).fetchone()
    if (not link or not journal_lane(dict(row), dict(link), epoch=claim.epoch)
            or fingerprint([dict(link), row["message"]]) != claim.binding):
        raise FenceLost("canonical_link_changed")
    delivery = c.execute("""SELECT status FROM ne_delivery
        WHERE event_id=? AND version=? AND topic=?""" + lock,
        (link["event_id"], link["version"], link["topic"])).fetchone()
    if not delivery or delivery["status"] != "outbox":
        raise FenceLost("canonical_delivery_changed")
    return dict(row), dict(link)


def _move(c, claim, row, status, reason):
    changed = c.execute("""UPDATE scanner_telegram_outbox
        SET status=?,attempts=?,last_error=?,
            sent_at=CASE WHEN ?='sent' THEN (SELECT updated_at FROM scanner_settings WHERE key=?) END
        WHERE id=? AND dedupe_key=? AND event_type=? AND status=? AND attempts=?
          AND next_attempt_at=? AND message=? AND sent_at IS NULL""",
        (status, claim.attempt, reason, status, claim.key, claim.row_id, row["dedupe_key"],
         row["event_type"], row["status"], row["attempts"], row["next_attempt_at"], row["message"]))
    if changed.rowcount != 1:
        raise FenceLost("outbox_compare_and_swap_failed")


def run_attempt(claim: Claim, *, transaction, admit, send, clock) -> Outcome:
    """Commit intent, verify in a fresh transaction, call once, then commit receipt.

    admit(c, claim, row, link) must be read-only, DB-local and return exactly
    True twice. send must use only the supplied frozen fields with no implicit
    retries, returning (HTTP status, decoded body). Exceptions propagate; never
    infer non-delivery from an exception or an unconfirmed commit.
    """
    with transaction(True) as c:
        row, link = _locked(c, claim, "cn1_claimed")
        if admit(c, claim, row.copy(), link) is not True:
            raise FenceLost("canonical_admission_denied")
        arm(c, claim, clock=clock)
        _move(c, claim, row, "cn1_armed", _HOLD)

    # Only the invocation that performed the transition above reaches here.
    with transaction(True) as c:
        row, link = _locked(c, claim, "cn1_armed")
        if admit(c, claim, row.copy(), link) is not True:
            raise FenceLost("canonical_admission_denied")
        require_armed(c, claim, clock=clock)

    # No transaction spans the external boundary. Recheck after lock release.
    if clock() >= claim.deadline:
        raise FenceLost("expired_before_send")
    response = send(chat_id=claim.chat_id, thread_id=claim.thread_id, message=row["message"])
    status, body = response if type(response) is tuple and len(response) == 2 else (None, None)

    with transaction(True) as c:
        row, _ = _locked(c, claim, "cn1_armed")
        outcome = record_response(c, claim, status, body, clock=clock)
        # Even a known 429 remains terminal here. No generic retry or fallback.
        _move(c, claim, row, *_RESULTS[outcome.kind])
    return outcome


def expire_attempt(claim: Claim, *, transaction, clock) -> None:
    """Only an expired exact armed pair can advance to manual review."""
    with transaction(True) as c:
        row, _ = _locked(c, claim, "cn1_armed")
        expire_armed(c, claim, clock=clock)
        _move(c, claim, row, "cn1_unknown", _HOLD)
