"""SQLite persistence, ACK validation, delivery leases, and offline replay."""

import json
import sqlite3
import threading
import time
import uuid


class Store:
    """Small transaction-per-operation store shared by API and WebSocket paths."""

    ACTIVE_STATUSES = ("PENDING", "OFFLINE", "RETRYING", "FORWARDED", "TIMEOUT")

    def __init__(self, path="messagetrace.db", timeout=5):
        self.path = str(path)
        self.timeout = timeout
        self.lock = threading.RLock()
        with self.db() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS messages(
                    id TEXT PRIMARY KEY, sender TEXT NOT NULL, recipient TEXT NOT NULL,
                    body TEXT NOT NULL, created REAL NOT NULL, status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
                    last_sent REAL, acked REAL
                );
                CREATE TABLE IF NOT EXISTS events(
                    id TEXT PRIMARY KEY, message_id TEXT, type TEXT NOT NULL,
                    source TEXT, target TEXT, timestamp REAL NOT NULL,
                    simulated INTEGER NOT NULL DEFAULT 0, details TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS faults(
                    id TEXT PRIMARY KEY, target TEXT NOT NULL, kind TEXT NOT NULL,
                    active INTEGER NOT NULL, params TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS event_message_idx ON events(message_id, timestamp);
                CREATE INDEX IF NOT EXISTS active_fault_idx ON faults(target, active, created);
                CREATE INDEX IF NOT EXISTS pending_recipient_idx ON messages(recipient, status, created);
            """)
            # Databases created by the first prototype do not yet have delivery timestamps.
            columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
            if "last_sent" not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN last_sent REAL")
            if "acked" not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN acked REAL")

    def db(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def event(self, typ, message_id=None, source=None, target=None, simulated=False, details=None):
        event_id, now = str(uuid.uuid4()), time.time()
        payload = details or {}
        with self.db() as conn:
            conn.execute(
                "INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",
                (event_id, message_id, typ, source, target, now, int(simulated), json.dumps(payload)),
            )
        return {
            "event_id": event_id, "message_id": message_id, "type": typ,
            "source": source, "target": target, "timestamp": now,
            "simulated": bool(simulated), "details": payload,
        }

    def create(self, sender, recipient, body):
        message_id, now = str(uuid.uuid4()), time.time()
        with self.db() as conn:
            conn.execute(
                "INSERT INTO messages(id,sender,recipient,body,created,status) VALUES(?,?,?,?,?,?)",
                (message_id, sender, recipient, body, now, "PENDING"),
            )
        self.event("RECEIVED", message_id, sender, recipient)
        return self.get(message_id)

    def get(self, message_id):
        with self.db() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        return dict(row) if row else None

    def update(self, message_id, status, error=None, increment=False, sent=False):
        now = time.time()
        with self.db() as conn:
            conn.execute(
                "UPDATE messages SET status=?,last_error=?,attempts=attempts+?,last_sent=CASE WHEN ? THEN ? ELSE last_sent END WHERE id=?",
                (status, error, int(increment), int(sent), now, message_id),
            )
            row = conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        return dict(row) if row else None

    def ack(self, message_id, recipient):
        """Accept ACK only for its recipient and only after a delivery attempt."""
        with self.db() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
            if not row:
                return False, "unknown_message"
            msg = dict(row)
            if recipient != msg["recipient"]:
                return False, "wrong_recipient"
            if msg["status"] == "ACKED":
                return True, "duplicate"
            if msg["status"] not in ("FORWARDED", "RETRYING", "TIMEOUT"):
                return False, "not_forwarded"
            conn.execute("UPDATE messages SET status='ACKED',last_error=NULL,acked=? WHERE id=?", (time.time(), message_id))
        self.event("ACKED", message_id, recipient, msg["sender"])
        return True, "accepted"

    def pending(self, recipient):
        marks = ",".join("?" for _ in self.ACTIVE_STATUSES)
        with self.db() as conn:
            rows = conn.execute(
                f"SELECT * FROM messages WHERE recipient=? AND status IN ({marks}) ORDER BY created",
                (recipient, *self.ACTIVE_STATUSES),
            ).fetchall()
        return [dict(row) for row in rows]

    def query(self, message_id):
        msg = self.get(message_id)
        if not msg:
            return None
        with self.db() as conn:
            rows = conn.execute("SELECT * FROM events WHERE message_id=? ORDER BY timestamp,id", (message_id,)).fetchall()
        return {"message": msg, "events": [self.decode_event(row) for row in rows]}

    @staticmethod
    def decode_event(row):
        value = dict(row)
        value["simulated"] = bool(value["simulated"])
        try:
            value["details"] = json.loads(value["details"])
        except (TypeError, json.JSONDecodeError):
            # Preserve corrupt payload text so the diagnostic layer can report it.
            pass
        return value

    def event_list(self, limit=100, message_id=None):
        with self.db() as conn:
            if message_id:
                rows = conn.execute(
                    "SELECT * FROM events WHERE message_id=? ORDER BY timestamp DESC,id DESC LIMIT ?",
                    (message_id, limit),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM events ORDER BY timestamp DESC,id DESC LIMIT ?", (limit,)).fetchall()
        return [self.decode_event(row) for row in rows]

    def stale_forwarded(self, before):
        with self.db() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE status='FORWARDED' AND last_sent<=? ORDER BY last_sent",
                (before,),
            ).fetchall()
        return [dict(row) for row in rows]

    def active_fault(self, target):
        with self.db() as conn:
            row = conn.execute(
                "SELECT * FROM faults WHERE target=? AND active=1 ORDER BY created DESC,id DESC LIMIT 1", (target,)
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["params"] = json.loads(result["params"])
        return result
