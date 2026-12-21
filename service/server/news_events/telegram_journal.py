"""Inactive canonical receipt journal. No dispatcher, claim creation or retries.

The caller must own a write transaction, verify the live outbox/control state,
and commit the paired outbox change before acting on a successful transition.
A stored armed record is never permission to repeat an external request.
"""
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .telegram_receipt import UNKNOWN, Outcome, classify


class FenceLost(RuntimeError):
    """The exact expected record or the permitted time window was lost."""


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("aware_datetime_required")
    return value.astimezone(timezone.utc)


def _wire(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class Claim:
    """One pre-existing claim. Binding is the digest of the frozen canonical plan."""
    row_id: int
    epoch: int
    attempt: int
    owner: str
    deadline: datetime
    binding: str
    chat_id: int = field(repr=False)
    thread_id: int | None = field(repr=False)

    def __post_init__(self):
        if (type(self.row_id) is not int or self.row_id <= 0
                or type(self.epoch) is not int or self.epoch < 0
                or type(self.attempt) is not int or self.attempt <= 0
                or type(self.owner) is not str or not re.fullmatch("[0-9a-f]{32}", self.owner)
                or type(self.binding) is not str or not re.fullmatch("[0-9a-f]{64}", self.binding)
                or type(self.chat_id) is not int or self.chat_id == 0
                or (self.thread_id is not None and (type(self.thread_id) is not int or self.thread_id <= 0))):
            raise ValueError("invalid_canonical_claim")
        _utc(self.deadline)

    @property
    def key(self):
        return f"canonical_dispatch_v1:{self.row_id}"

    def _value(self, state, *, message_id=None, retry_after=None):
        destination = _wire([self.chat_id, self.thread_id]).encode()
        return _wire(dict(version=1, row_id=self.row_id, epoch=self.epoch,
                          attempt=self.attempt, owner=self.owner, binding=self.binding,
                          deadline=_utc(self.deadline).isoformat(), state=state,
                          destination=hashlib.sha256(destination).hexdigest(),
                          message_id=message_id, retry_after=retry_after))

    def claimed_value(self) -> str:
        return self._value("claimed")


def _require(c, claim, before, clock, *, expired=False):
    # Lock first: a worker waiting on another transaction may cross its deadline.
    # PostgreSQL uses the repository's connection adapter. SQLite's no-op UPDATE
    # also acquires a writer lock for a deferred transaction.
    params = (claim.key, before)
    if getattr(c, "_backend", None) == "postgres" and not c.autocommit:
        locked = c.execute("""SELECT 1 FROM scanner_settings
            WHERE key=? AND value_json=? FOR UPDATE""", params).fetchone() is not None
    elif getattr(c, "in_transaction", False):
        locked = c.execute("""UPDATE scanner_settings SET value_json=value_json
            WHERE key=? AND value_json=?""", params).rowcount == 1
    else:
        raise RuntimeError("caller_write_transaction_required")
    if not locked:
        raise FenceLost("journal_missing_or_changed")
    now = _utc(clock())
    if (now >= _utc(claim.deadline)) != expired:
        raise FenceLost("outside_transition_window")
    return now


def _change(c, claim, before, after, clock, *, expired=False):
    now = _require(c, claim, before, clock, expired=expired)
    changed = c.execute("""UPDATE scanner_settings SET value_json=?,updated_at=?
        WHERE key=? AND value_json=?""", (after, now.isoformat(), claim.key, before))
    if changed.rowcount != 1:
        raise FenceLost("journal_compare_and_swap_failed")


def arm(c, claim: Claim, *, clock) -> None:
    """Only an unexpired, exact claimed record can advance once."""
    _change(c, claim, claim.claimed_value(), claim._value("armed"), clock)


def require_armed(c, claim: Claim, *, clock) -> None:
    """Check the full committed intent, never grant a new attempt from it."""
    _require(c, claim, claim._value("armed"), clock)


def record_response(c, claim: Claim, status, body, *, clock) -> Outcome:
    """Store only the classified result. Missing transport evidence means unknown."""
    result = classify(status, body, chat_id=claim.chat_id, thread_id=claim.thread_id)
    after = claim._value(result.kind, message_id=result.message_id, retry_after=result.retry_after)
    _change(c, claim, claim._value("armed"), after, clock)
    return result


def expire_armed(c, claim: Claim, *, clock) -> None:
    """A possibly accepted request must be reconciled, not reclaimed."""
    _change(c, claim, claim._value("armed"), claim._value(UNKNOWN.kind), clock, expired=True)
