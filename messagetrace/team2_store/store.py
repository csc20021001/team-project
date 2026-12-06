"""SQLite persistence for messages, delivery events, and injected faults."""

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager


SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
    id TEXT PRIMARY KEY,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    last_sent REAL,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS events(
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    message_id TEXT,
    source TEXT,
    target TEXT,
    timestamp REAL NOT NULL,
    simulated INTEGER NOT NULL DEFAULT 0,
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS faults(
    id TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    kind TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    params TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_message ON events(message_id);
"""


def _parse_details(value):
    """Keep unreadable details as stored so diagnostics can report them."""
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return value
    return parsed if isinstance(parsed, dict) else value


def _event_from_row(row):
    event = dict(row)
    event["simulated"] = bool(event["simulated"])
    event["details"] = _parse_details(event["details"])
    return event


class Store:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        with self.db() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def db(self):
        """Yield a fresh connection per use, so no connection is shared across threads."""
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def create(self, sender, recipient, body):
        message_id = str(uuid.uuid4())
        with self.db() as conn:
            conn.execute(
                "INSERT INTO messages(id,sender,recipient,body,status,attempts,created) VALUES(?,?,?,?,?,?,?)",
                (message_id, sender, recipient, body, "RECEIVED", 0, time.time()),
            )
            self._insert_event(conn, "RECEIVED", message_id, sender, recipient)
        return self.get(message_id)

    def get(self, message_id):
        with self.db() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        return dict(row) if row else None

    def update(self, message_id, status, reason=None, increment=False, sent=False):
        with self.db() as conn:
            conn.execute(
                "UPDATE messages SET status=?, reason=?, attempts=attempts+?, "
                "last_sent=COALESCE(?,last_sent) WHERE id=?",
                (status, reason, int(increment), time.time() if sent else None, message_id),
            )
        return self.get(message_id)

    def message_list(self, status=None, limit=100):
        """Return the most recent messages, oldest first."""
        with self.db() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE ? IS NULL OR status=? ORDER BY created DESC, rowid DESC LIMIT ?",
                (status, status, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def pending(self, role):
        with self.db() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE recipient=? AND status!='ACKED' ORDER BY created, rowid",
                (role,),
            ).fetchall()
        return [dict(row) for row in rows]

    def stale_forwarded(self, cutoff):
        with self.db() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE status='FORWARDED' AND last_sent<? ORDER BY last_sent, rowid",
                (cutoff,),
            ).fetchall()
        return [dict(row) for row in rows]

    def ack(self, message_id, role):
        with self.db() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
            if not row:
                return False, "not_found"
            if row["recipient"] != role:
                return False, "wrong_recipient"
            changed = conn.execute(
                "UPDATE messages SET status='ACKED', reason=NULL WHERE id=? AND status!='ACKED'",
                (message_id,),
            ).rowcount
            if not changed:
                return False, "already_acked"
            self._insert_event(conn, "ACKED", message_id, row["sender"], role)
        return True, "acked"

    def _insert_event(self, conn, type, message_id=None, source=None, target=None,
                      simulated=False, details=None):
        event = {
            "id": str(uuid.uuid4()), "type": type, "message_id": message_id, "source": source,
            "target": target, "timestamp": time.time(), "simulated": bool(simulated),
            "details": dict(details or {}),
        }
        conn.execute(
            "INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",
            (event["id"], type, message_id, source, target, event["timestamp"],
             int(event["simulated"]), json.dumps(event["details"])),
        )
        return event

    def event(self, type, message_id=None, source=None, target=None, simulated=False, details=None):
        with self.db() as conn:
            return self._insert_event(conn, type, message_id, source, target, simulated, details)

    def event_list(self, limit):
        """Return the most recent events, oldest first."""
        with self.db() as conn:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY timestamp DESC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_event_from_row(row) for row in reversed(rows)]

    def query(self, message_id):
        message = self.get(message_id)
        if not message:
            return None
        with self.db() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE message_id=? ORDER BY timestamp, rowid", (message_id,)
            ).fetchall()
        return {"message": message, "events": [_event_from_row(row) for row in rows]}

    def active_fault(self, target):
        with self.db() as conn:
            row = conn.execute(
                "SELECT * FROM faults WHERE target=? AND active=1 ORDER BY created DESC, rowid DESC LIMIT 1",
                (target,),
            ).fetchone()
        if not row:
            return None
        return {"id": row["id"], "kind": row["kind"], "target": row["target"],
                "params": json.loads(row["params"])}
