"""Test-only rehearsal of one preclaimed canonical attempt.

No sender implementation, credentials or network. The only external-effect
substitute is a thread-safe call recorder. Uses synthetic state in a disposable
test schema or the SQLite fixture, never the application's dispatch loop.
"""
import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from threading import Lock

from news_events.model import fingerprint
from news_events.store import Store
from news_events.telegram_attempt import expire_attempt, run_attempt
from news_events.telegram_journal import Claim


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

    def attempt(self, response=ACK, *, claim=None, interrupt=None, admit=None, clock=None):
        claim = claim or self.claim
        phase = 0
        in_transaction = False

        @contextmanager
        def transaction(write):
            nonlocal phase, in_transaction
            phase += 1  # arm, verify, complete
            with self.store.transaction(write) as c:
                in_transaction = True
                yield c
                if phase == 3 and interrupt == "receipt_rollback":
                    raise Interrupted(interrupt)
            in_transaction = False
            if ((phase == 1 and interrupt == "arm_commit_uncertain")
                    or (phase == 3 and interrupt == "receipt_commit_uncertain")):
                raise Interrupted(interrupt)

        def eligible(c, current, row, link):
            return row["message"] == MESSAGE and link == LINK

        def record(*, chat_id, thread_id, message):
            assert not in_transaction
            assert (chat_id, thread_id, message) == (-100123, 52, MESSAGE)
            row, receipt = self.snapshot()
            assert (row["status"], receipt["state"]) == ("cn1_armed", "armed")
            assert (receipt["owner"], receipt["binding"]) == (claim.owner, claim.binding)
            with self.lock:
                self.calls.append((claim.row_id, claim.owner))
            if interrupt == "after_recorded_effect":
                raise Interrupted(interrupt)
            return response

        return run_attempt(claim, transaction=transaction, admit=admit or eligible,
                           send=record, clock=clock or (lambda: NOW))

    def sweep(self):
        expire_attempt(self.claim, transaction=self.store.transaction,
                       clock=lambda: NOW + timedelta(seconds=301))
