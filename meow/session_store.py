import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
import os


class SessionStore:
    def __init__(self, path=None):
        if path is None:
            data_dir = Path(os.getenv("MEOW_DATA_DIR", Path.home() / ".meow"))
            path = data_dir / "sessions.sqlite3"
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connect().close()

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                workspace TEXT NOT NULL,
                title TEXT NOT NULL,
                history TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS checkpoints (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                name TEXT NOT NULL,
                workspace TEXT NOT NULL,
                snapshot TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                model TEXT,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                estimated INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS request_metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                method TEXT NOT NULL,
                path TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                duration_ms INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pending_confirmations (
                id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                expires_at REAL NOT NULL,
                session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS usage_reservations (
                session_id TEXT PRIMARY KEY,
                tokens INTEGER NOT NULL,
                expires_at REAL NOT NULL
            );
            """
        )
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(usage)")}
        if "estimated" not in columns:
            conn.execute("ALTER TABLE usage ADD COLUMN estimated INTEGER NOT NULL DEFAULT 0")
        confirmation_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(pending_confirmations)")
        }
        if "session_id" not in confirmation_columns:
            conn.execute(
                "ALTER TABLE pending_confirmations ADD COLUMN session_id TEXT "
                "REFERENCES sessions(id) ON DELETE CASCADE"
            )
        return conn

    def create_confirmation(self, confirmation_id, payload, expires_at, max_pending, now=None):
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now = time.time() if now is None else now
                conn.execute("DELETE FROM pending_confirmations WHERE expires_at <= ?", (now,))
                count = conn.execute("SELECT COUNT(*) FROM pending_confirmations").fetchone()[0]
                if count >= max_pending:
                    conn.rollback()
                    return False
                conn.execute(
                    "INSERT INTO pending_confirmations(id, payload, expires_at, session_id) "
                    "VALUES (?, ?, ?, ?)",
                    (confirmation_id, json.dumps(payload), expires_at, payload.get("session_id")),
                )
                conn.commit()
                return True
            finally:
                conn.close()

    def consume_confirmation(self, confirmation_id, now=None):
        now = time.time() if now is None else now
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT payload, expires_at FROM pending_confirmations WHERE id=?",
                    (confirmation_id,),
                ).fetchone()
                if row is None:
                    conn.rollback()
                    return None
                conn.execute("DELETE FROM pending_confirmations WHERE id=?", (confirmation_id,))
                conn.commit()
            finally:
                conn.close()
        if row["expires_at"] <= now:
            return None
        return json.loads(row["payload"])

    def purge_expired_confirmations(self, now=None):
        now = time.time() if now is None else now
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM pending_confirmations WHERE expires_at <= ?", (now,))
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def create(self, workspace, title="New session", history=None):
        session_id = str(uuid.uuid4())
        now = self._now()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO sessions(id, workspace, title, history, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, str(workspace), title, json.dumps(history or []), now, now),
            )
            conn.commit()
            conn.close()
        return self.get(session_id)

    def get(self, session_id):
        with self._lock:
            conn = self._connect()
            row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            conn.close()
        if not row:
            return None
        return self._session_row(row)

    def list(self, workspace=None):
        with self._lock:
            conn = self._connect()
            if workspace:
                rows = conn.execute(
                    "SELECT * FROM sessions WHERE workspace=? ORDER BY updated_at DESC",
                    (str(workspace),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM sessions ORDER BY updated_at DESC").fetchall()
            conn.close()
        return [self._session_row(row) for row in rows]

    def save(self, session_id, history, title=None):
        now = self._now()
        with self._lock:
            conn = self._connect()
            if title:
                conn.execute(
                    "UPDATE sessions SET history=?, title=?, updated_at=? WHERE id=?",
                    (json.dumps(history), title, now, session_id),
                )
            else:
                conn.execute(
                    "UPDATE sessions SET history=?, updated_at=? WHERE id=?",
                    (json.dumps(history), now, session_id),
                )
            conn.commit()
            updated = conn.total_changes > 0
            conn.close()
        return updated

    def delete(self, session_id):
        with self._lock:
            conn = self._connect()
            cur = conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            conn.commit()
            conn.close()
            return cur.rowcount > 0

    def checkpoint(self, session_id, name, workspace, snapshot):
        checkpoint_id = str(uuid.uuid4())
        now = self._now()
        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO checkpoints(id, session_id, name, workspace, snapshot, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (checkpoint_id, session_id, name, str(workspace), json.dumps(snapshot), now),
            )
            conn.commit()
            conn.close()
        return self.get_checkpoint(checkpoint_id)

    def get_checkpoint(self, checkpoint_id):
        with self._lock:
            conn = self._connect()
            row = conn.execute("SELECT * FROM checkpoints WHERE id=?", (checkpoint_id,)).fetchone()
            conn.close()
        return dict(row) | {"snapshot": json.loads(row["snapshot"])} if row else None

    def list_checkpoints(self, session_id):
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT id, session_id, name, workspace, created_at FROM checkpoints "
                "WHERE session_id=? ORDER BY created_at DESC",
                (session_id,),
            ).fetchall()
            conn.close()
        return [dict(row) for row in rows]

    def record_usage(self, session_id, model, input_tokens=0, output_tokens=0, duration_ms=0, estimated=False):
        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO usage(session_id, model, input_tokens, output_tokens, duration_ms, estimated, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (session_id, model, input_tokens, output_tokens, duration_ms, int(estimated), self._now()),
            )
            if session_id:
                conn.execute("DELETE FROM usage_reservations WHERE session_id=?", (session_id,))
            conn.commit()
            conn.close()

    def reserve_usage(self, session_id, prompt_estimate, budget, max_output_tokens, now=None,
                      reservation_ttl=300):
        if not session_id:
            return None
        now = time.time() if now is None else now
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM usage_reservations WHERE expires_at <= ?", (now,))
                active = conn.execute(
                    "SELECT 1 FROM usage_reservations WHERE session_id=?", (session_id,)
                ).fetchone()
                if active:
                    conn.rollback()
                    raise RuntimeError("another model request is already using this session's token budget")
                row = conn.execute(
                    "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) "
                    "FROM usage WHERE session_id=?",
                    (session_id,),
                ).fetchone()
                remaining = budget - int(row[0]) - prompt_estimate
                if remaining < 1:
                    conn.rollback()
                    raise ValueError(f"the estimated {budget}-token session budget is exhausted")
                output_limit = min(remaining, max_output_tokens)
                conn.execute(
                    "INSERT INTO usage_reservations(session_id, tokens, expires_at) VALUES (?, ?, ?)",
                    (session_id, prompt_estimate + output_limit, now + reservation_ttl),
                )
                conn.commit()
                return output_limit
            finally:
                conn.close()

    def release_usage_reservation(self, session_id):
        if not session_id:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM usage_reservations WHERE session_id=?", (session_id,))
                conn.commit()
            finally:
                conn.close()

    def usage(self, session_id=None):
        with self._lock:
            conn = self._connect()
            if session_id:
                row = conn.execute(
                    "SELECT COUNT(*) calls, COALESCE(SUM(input_tokens),0) input_tokens, "
                    "COALESCE(SUM(output_tokens),0) output_tokens, COALESCE(SUM(duration_ms),0) duration_ms, "
                    "COALESCE(SUM(estimated),0) estimated_calls "
                    "FROM usage WHERE session_id=?",
                    (session_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) calls, COALESCE(SUM(input_tokens),0) input_tokens, "
                    "COALESCE(SUM(output_tokens),0) output_tokens, COALESCE(SUM(duration_ms),0) duration_ms, "
                    "COALESCE(SUM(estimated),0) estimated_calls "
                    "FROM usage",
                ).fetchone()
            conn.close()
        return dict(row)

    def record_request(self, method, path, status_code, duration_ms):
        with self._lock:
            conn = self._connect()
            conn.execute(
                "INSERT INTO request_metrics(method, path, status_code, duration_ms, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (method, path, status_code, duration_ms, self._now()),
            )
            conn.execute(
                "DELETE FROM request_metrics WHERE id NOT IN "
                "(SELECT id FROM request_metrics ORDER BY id DESC LIMIT 50000)"
            )
            conn.commit()
            conn.close()

    def telemetry(self):
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT method, path, COUNT(*) AS requests, "
                "ROUND(AVG(duration_ms), 1) AS avg_duration_ms, "
                "SUM(CASE WHEN status_code >= 500 THEN 1 ELSE 0 END) AS errors "
                "FROM request_metrics GROUP BY method, path ORDER BY requests DESC"
            ).fetchall()
            conn.close()
        return [dict(row) for row in rows]

    @staticmethod
    def _now():
        import datetime
        return datetime.datetime.now(datetime.timezone.utc).isoformat()

    @staticmethod
    def _session_row(row):
        return {
            "id": row["id"],
            "workspace": row["workspace"],
            "title": row["title"],
            "history": json.loads(row["history"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
