"""SQLite-хранилище диалогов, сообщений, статистики и проектов."""

import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    model TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    reasoning TEXT NOT NULL DEFAULT '',
    model TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'done',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT,
    provider TEXT,
    model TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL,
    balance_after_usd REAL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_log(created_at);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    dir TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY,
    amount_rub REAL NOT NULL DEFAULT 0,
    amount_rub_kopecks INTEGER NOT NULL DEFAULT 0,
    amount_usd REAL NOT NULL DEFAULT 0,
    usd_micro INTEGER NOT NULL DEFAULT 0,
    fx_rate REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    payment_url TEXT NOT NULL DEFAULT '',
    provider_tx_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    saved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_saved ON payments(saved_at);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def utc_now():
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _preview(text, limit=140):
    if not text:
        return ""
    clean = re.sub(r"```.*?```", " [код] ", str(text), flags=re.S)
    clean = re.sub(r"[#>*_`~\-\[\]()]+", " ", clean)
    clean = " ".join(clean.split())
    if len(clean) > limit:
        clean = clean[: limit - 1].rstrip() + "…"
    return clean


def _conv_public(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "model": row["model"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _message_public(row):
    return {
        "id": row["id"],
        "conversation_id": row["conversation_id"],
        "role": row["role"],
        "content": row["content"],
        "reasoning": row["reasoning"] if "reasoning" in row.keys() else "",
        "model": row["model"],
        "input_tokens": row["input_tokens"],
        "output_tokens": row["output_tokens"],
        "status": row["status"],
        "created_at": row["created_at"],
    }


class Database:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.init()

    def connect(self):
        conn = sqlite3.connect(str(self.path), timeout=25)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 25000")
        return conn

    def init(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.executescript(SCHEMA)
            # Небольшая миграция для баз, созданных до появления поля reasoning.
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(messages)").fetchall()}
            if "reasoning" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN reasoning TEXT NOT NULL DEFAULT ''")
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Диалоги
    # ------------------------------------------------------------------
    def create_conversation(self, title="Новый чат", model=None):
        cid = uuid.uuid4().hex
        now = utc_now()
        with self._lock:
            conn = self.connect()
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO conversations (id, title, model, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                        (cid, (title or "Новый чат")[:200], model, now, now),
                    )
                row = conn.execute("SELECT * FROM conversations WHERE id = ?", (cid,)).fetchone()
                return _conv_public(row)
            finally:
                conn.close()

    def get_conversation(self, conversation_id, include_messages=False):
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
            if not row:
                return None
            conv = _conv_public(row)
            if include_messages:
                msgs = conn.execute(
                    "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC", (conversation_id,)
                ).fetchall()
                conv["messages"] = [_message_public(m) for m in msgs]
            return conv
        finally:
            conn.close()

    def list_conversations(self):
        conn = self.connect()
        try:
            rows = conn.execute(
                """
                SELECT c.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                       (SELECT m.content FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_content,
                       (SELECT m.role FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_role
                FROM conversations c
                ORDER BY c.updated_at DESC, c.rowid DESC
                """
            ).fetchall()
            result = []
            for row in rows:
                item = _conv_public(row)
                item["message_count"] = row["message_count"]
                item["preview"] = _preview(row["last_content"])
                item["last_role"] = row["last_role"] or ""
                result.append(item)
            return result
        finally:
            conn.close()

    def update_conversation(self, conversation_id, title=None, model=None):
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
            if not row:
                return None
            fields = []
            params = []
            if title is not None:
                fields.append("title = ?")
                params.append(title)
            if model is not None:
                fields.append("model = ?")
                params.append(model)
            if fields:
                fields.append("updated_at = ?")
                params.append(utc_now())
                params.append(conversation_id)
                with conn:
                    conn.execute(f"UPDATE conversations SET {', '.join(fields)} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
            return _conv_public(row) if row else None
        finally:
            conn.close()

    def delete_conversation(self, conversation_id):
        conn = self.connect()
        try:
            with conn:
                cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            return cur.rowcount > 0
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Сообщения
    # ------------------------------------------------------------------
    def add_message(self, conversation_id, role, content, model=None, input_tokens=0, output_tokens=0,
                    status="done", reasoning=""):
        now = utc_now()
        with self._lock:
            conn = self.connect()
            try:
                with conn:
                    cur = conn.execute(
                        """INSERT INTO messages
                           (conversation_id, role, content, reasoning, model, input_tokens, output_tokens, status, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (conversation_id, role, content or "", reasoning or "", model, int(input_tokens or 0),
                         int(output_tokens or 0), status or "done", now),
                    )
                    conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
                    row = conn.execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone()
                return _message_public(row)
            finally:
                conn.close()

    def list_messages(self, conversation_id):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC", (conversation_id,)
            ).fetchall()
            return [_message_public(r) for r in rows]
        finally:
            conn.close()

    def touch_conversation(self, conversation_id, updated_at=None):
        conn = self.connect()
        try:
            with conn:
                conn.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = ?", (updated_at or utc_now(), conversation_id)
                )
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Статистика и расход
    # ------------------------------------------------------------------
    def log_usage(self, conversation_id, provider, model, input_tokens, output_tokens, cost_usd=None, balance_after_usd=None):
        with self._lock:
            conn = self.connect()
            try:
                with conn:
                    conn.execute(
                        """INSERT INTO usage_log
                           (conversation_id, provider, model, input_tokens, output_tokens, cost_usd, balance_after_usd, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (conversation_id, provider, model, int(input_tokens or 0), int(output_tokens or 0),
                         cost_usd, balance_after_usd, utc_now()),
                    )
            finally:
                conn.close()

    def stats(self, conversations_count=None, projects_count=None):
        now = datetime.now(timezone.utc)
        today_start = now.strftime("%Y-%m-%dT00:00:00.000Z")
        conn = self.connect()
        try:
            total = conn.execute(
                """SELECT COUNT(*) AS requests,
                          COALESCE(SUM(input_tokens), 0) AS input_tokens,
                          COALESCE(SUM(output_tokens), 0) AS output_tokens,
                          COALESCE(SUM(cost_usd), 0) AS cost_usd,
                          MAX(created_at) AS last_request_at
                   FROM usage_log"""
            ).fetchone()
            today = conn.execute(
                """SELECT COUNT(*) AS requests,
                          COALESCE(SUM(input_tokens + output_tokens), 0) AS tokens
                   FROM usage_log WHERE created_at >= ?""",
                (today_start,),
            ).fetchone()
            model_rows = conn.execute(
                """SELECT model, COUNT(*) AS requests,
                          SUM(input_tokens) AS input_tokens,
                          SUM(output_tokens) AS output_tokens,
                          SUM(cost_usd) AS cost_usd
                   FROM usage_log GROUP BY model ORDER BY requests DESC"""
            ).fetchall()
            bal = conn.execute(
                "SELECT balance_after_usd, created_at FROM usage_log WHERE balance_after_usd IS NOT NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
            last_balance_usd = bal["balance_after_usd"] if bal else None
            balance_checked_at = bal["created_at"] if bal else None
            # Свежий баланс, полученный через GET /v1/balance, важнее последнего заголовка X-Balance-USD.
            meta_rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta").fetchall()}
            meta_usd = meta_rows.get("last_balance_usd")
            meta_at = meta_rows.get("last_balance_at")
            if meta_usd is not None and meta_at and (not balance_checked_at or meta_at >= balance_checked_at):
                try:
                    last_balance_usd = float(meta_usd)
                    balance_checked_at = meta_at
                except (TypeError, ValueError):
                    pass
            cost_rows = conn.execute(
                "SELECT COUNT(*) AS n FROM usage_log WHERE cost_usd IS NOT NULL"
            ).fetchone()
            msgs = conn.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"]
            convs = (
                conversations_count
                if conversations_count is not None
                else conn.execute("SELECT COUNT(*) AS n FROM conversations").fetchone()["n"]
            )
            return {
                "requests": total["requests"] or 0,
                "input_tokens": total["input_tokens"] or 0,
                "output_tokens": total["output_tokens"] or 0,
                "total_tokens": (total["input_tokens"] or 0) + (total["output_tokens"] or 0),
                "cost_usd": round(float(total["cost_usd"] or 0.0), 6),
                "priced_requests": cost_rows["n"] or 0,
                "today_requests": today["requests"] or 0,
                "today_tokens": today["tokens"] or 0,
                "last_request_at": total["last_request_at"],
                "last_balance_usd": last_balance_usd,
                "balance_checked_at": balance_checked_at,
                "by_model": [
                    {
                        "model": r["model"] or "—",
                        "requests": r["requests"],
                        "input_tokens": r["input_tokens"] or 0,
                        "output_tokens": r["output_tokens"] or 0,
                        "cost_usd": round(float(r["cost_usd"] or 0.0), 6),
                    }
                    for r in model_rows
                ],
                "messages": msgs or 0,
                "conversations": convs or 0,
                "projects": projects_count or 0,
            }
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Проекты
    # ------------------------------------------------------------------
    def create_project(self, name, dir_name):
        pid = uuid.uuid4().hex[:12]
        now = utc_now()
        with self._lock:
            conn = self.connect()
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO projects (id, name, dir, created_at) VALUES (?, ?, ?, ?)",
                        (pid, name, dir_name, now),
                    )
                row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def list_projects(self):
        conn = self.connect()
        try:
            rows = conn.execute("SELECT * FROM projects ORDER BY created_at ASC, rowid ASC").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_project(self, project_id):
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def find_project_by_name(self, name):
        low = (name or "").strip().casefold()
        for p in self.list_projects():
            if p["name"].casefold() == low:
                return p
        return None

    def rename_project(self, project_id, name):
        conn = self.connect()
        try:
            with conn:
                conn.execute("UPDATE projects SET name = ? WHERE id = ?", (name, project_id))
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def delete_project(self, project_id):
        conn = self.connect()
        try:
            with conn:
                cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            return cur.rowcount > 0
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Баланс, пополнения, служебные метаданные
    # ------------------------------------------------------------------
    def set_meta(self, key, value):
        with self._lock:
            conn = self.connect()
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (str(key), None if value is None else str(value)),
                    )
            finally:
                conn.close()

    def get_meta(self, key, default=None):
        conn = self.connect()
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (str(key),)).fetchone()
            return row["value"] if row and row["value"] is not None else default
        finally:
            conn.close()

    def add_payment(self, payment):
        """Сохраняет созданный счёт на пополнение (без секретов)."""
        now = utc_now()
        try:
            created_at = str(payment.get("created_at") or now)
            with self._lock:
                conn = self.connect()
                try:
                    with conn:
                        conn.execute(
                            """INSERT INTO payments
                               (id, amount_rub, amount_rub_kopecks, amount_usd, usd_micro, fx_rate, status,
                                payment_url, provider_tx_id, created_at, saved_at)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                               ON CONFLICT(id) DO UPDATE SET
                                 amount_rub=excluded.amount_rub, amount_rub_kopecks=excluded.amount_rub_kopecks,
                                 amount_usd=excluded.amount_usd, usd_micro=excluded.usd_micro, fx_rate=excluded.fx_rate,
                                 status=excluded.status, payment_url=excluded.payment_url,
                                 provider_tx_id=excluded.provider_tx_id, created_at=excluded.created_at""",
                            (
                                str(payment.get("id") or uuid.uuid4().hex),
                                float(payment.get("amount_rub") or 0),
                                int(payment.get("amount_rub_kopecks") or 0),
                                float(payment.get("amount_usd") or 0),
                                int(payment.get("usd_micro") or 0),
                                payment.get("fx_rate"),
                                str(payment.get("status") or "pending"),
                                str(payment.get("payment_url") or ""),
                                str(payment.get("provider_tx_id") or ""),
                                created_at,
                                now,
                            ),
                        )
                    row = conn.execute("SELECT * FROM payments WHERE id = ?", (str(payment.get("id")),)).fetchone()
                    return dict(row) if row else None
                finally:
                    conn.close()
        except Exception:
            raise

    def list_payments(self, limit=12):
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM payments ORDER BY saved_at DESC, rowid DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
