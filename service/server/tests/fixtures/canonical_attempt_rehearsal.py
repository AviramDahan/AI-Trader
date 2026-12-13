"""Test-only rehearsal of one preclaimed canonical attempt.

No sender implementation, credentials or network. The only external-effect
substitute is a thread-safe call recorder. Uses synthetic state in a disposable
test schema or the SQLite fixture, never the application's dispatch loop.
"""
import json
from datetime import datetime, timedelta, timezone
from threading import Lock

from news_events.model import fingerprint
from news_events.store import Store
from news_events.telegram_journal import Claim, FenceLost, arm, expire_armed, record_response
from news_events.telegram_rollout import journal_lane


NOW = datetime(2026, 12, 13, 8, tzinfo=timezone.utc)
DUE = NOW + timedelta(seconds=30)
KEY = "canonical:synthetic:v1:market_news"
LINK = dict(dedupe_key=KEY, event_id="synthetic", version="v1", topic="market_news", epoch=3)
MESSAGE = "Synthetic message"
ACK = (200, {"ok": True, "result": {"chat": {"id": -100123}, "message_thread_id": 52, "message_id": 71}})
HOLD = '{"reason":"delivery_unknown_manual_review","terminal":true}'


class Interrupted(RuntimeError):
    pass


class Rehearsal:
    def __init__(self, connect):
        self.store = Store(connect, sandbox=True)
        self.calls = []
        self.lock = Lock()
        with self.store.transaction(True) as c:
            if getattr(c, "_backend", None) == "postgres":
                if not c.execute("SELECT current_schema() AS name").fetchone()["name"].startswith("test_"):
                    raise RuntimeError("disposable_schema_required")
            elif c.execute("PRAGMA application_id").fetchone()[0] != 20261213:
                raise RuntimeError("disposable_sqlite_required")
            c.execute("UPDATE ne_control SET mode='canonical', epoch=3, not_before=? WHERE id=1",
                      ((NOW - timedelta(days=1)).isoformat(),))
            c.execute("INSERT INTO ne_events VALUES('synthetic','{}','v1','analyzed',NULL,?,?)",
                      (NOW.isoformat(), NOW.isoformat()))
            c.execute("""INSERT INTO ne_delivery VALUES(
                'synthetic','v1','market_news','[]','outbox',?)""", (NOW.isoformat(),))
            c.execute("INSERT INTO ne_outbox VALUES(?,'synthetic','v1','market_news',3)", (KEY,))
            c.execute("""INSERT INTO scanner_telegram_outbox
                (dedupe_key,event_type,message,status,attempts,next_attempt_at,created_at)
                VALUES(?,'market_news',?,'cn1_claimed',0,?,?)""",
                      (KEY, MESSAGE, DUE.isoformat(), NOW.isoformat()))
            row_id = c.execute("SELECT id FROM scanner_telegram_outbox WHERE dedupe_key=?", (KEY,)).fetchone()[0]
            self.claim = Claim(row_id, 3, 1, "a"*32, DUE, fingerprint([LINK, MESSAGE]), -100123, 52)
            c.execute("INSERT INTO scanner_settings(key,value_json,updated_at) VALUES(?,?,?)",
                      (self.claim.key, self.claim.claimed_value(), NOW.isoformat()))

    def snapshot(self):
        with self.store.transaction() as c:
            row = c.execute("SELECT * FROM scanner_telegram_outbox WHERE id=?", (self.claim.row_id,)).fetchone()
            raw = c.execute("SELECT value_json FROM scanner_settings WHERE key=?", (self.claim.key,)).fetchone()
            return dict(row), json.loads(raw[0])

    def _locked(self, c, claim, expected):
        lock = " FOR UPDATE" if getattr(c, "_backend", None) == "postgres" else ""
        control = c.execute("SELECT * FROM ne_control WHERE id=1" + lock).fetchone()
        row = c.execute("SELECT * FROM scanner_telegram_outbox WHERE id=?" + lock, (claim.row_id,)).fetchone()
        link = c.execute("SELECT * FROM ne_outbox WHERE dedupe_key=?" + lock, (KEY,)).fetchone()
        delivery = c.execute("""SELECT status FROM ne_delivery WHERE event_id='synthetic'
            AND version='v1' AND topic='market_news'""" + lock).fetchone()
        if (not control or control["mode"] != "canonical" or control["epoch"] != claim.epoch
                or not row or not link or not delivery or delivery["status"] != "outbox"
                or not journal_lane(dict(row), dict(link), epoch=claim.epoch)
                or fingerprint([dict(link), row["message"]]) != claim.binding
                or row["status"] != expected or row["sent_at"] is not None
                or row["attempts"] != claim.attempt - int(expected == "cn1_claimed")
                or row["next_attempt_at"] != claim.deadline.isoformat()):
            raise FenceLost("outbox_binding_changed")
        return dict(row)

    @staticmethod
    def _move(c, row, status, attempts):
        sent_at = NOW.isoformat() if status == "sent" else None
        reason = HOLD if status in ("cn1_armed", "cn1_unknown") else None
        changed = c.execute("""UPDATE scanner_telegram_outbox
            SET status=?,attempts=?,sent_at=?,last_error=?
            WHERE id=? AND dedupe_key=? AND event_type=? AND status=? AND attempts=?
              AND next_attempt_at=? AND message=? AND sent_at IS NULL""",
            (status, attempts, sent_at, reason, row["id"], row["dedupe_key"], row["event_type"],
             row["status"], row["attempts"], row["next_attempt_at"], row["message"]))
        if changed.rowcount != 1:
            raise FenceLost("outbox_compare_and_swap_failed")

    def attempt(self, response=ACK, *, claim=None, interrupt=None):
        claim = claim or self.claim
        with self.store.transaction(True) as c:
            row = self._locked(c, claim, "cn1_claimed")
            arm(c, claim, clock=lambda: NOW)
            if interrupt == "between_arm_writes":
                raise Interrupted(interrupt)
            self._move(c, row, "cn1_armed", claim.attempt)
        if interrupt == "arm_commit_uncertain":
            raise Interrupted(interrupt)

        # A separate connection must see BOTH committed records before recording
        # the effect. A restarted attempt cannot reach here from an armed row.
        row, receipt = self.snapshot()
        if (row["status"] != "cn1_armed" or receipt["state"] != "armed"
                or receipt["owner"] != claim.owner or receipt["binding"] != claim.binding):
            raise FenceLost("unverified_arm")
        with self.lock:
            self.calls.append((claim.row_id, claim.owner))
        if interrupt == "after_recorded_effect":
            raise Interrupted(interrupt)

        with self.store.transaction(True) as c:
            row = self._locked(c, claim, "cn1_armed")
            outcome = record_response(c, claim, *response, clock=lambda: NOW)
            # Scheduling a retry is outside this rehearsal. Preserve a classified
            # rejection without putting it into a generic retry lane.
            status = {"ack": "sent", "unknown": "cn1_unknown",
                      "rejected": "failed", "rate_limited": "failed"}[outcome.kind]
            self._move(c, row, status, claim.attempt)
            if interrupt == "receipt_rollback":
                raise Interrupted(interrupt)
        if interrupt == "receipt_commit_uncertain":
            raise Interrupted(interrupt)
        return outcome

    def sweep(self):
        with self.store.transaction(True) as c:
            row = self._locked(c, self.claim, "cn1_armed")
            expire_armed(c, self.claim, clock=lambda: NOW + timedelta(seconds=301))
            self._move(c, row, "cn1_unknown", self.claim.attempt)
