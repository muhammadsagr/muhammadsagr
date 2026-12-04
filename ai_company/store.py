"""SQLite-backed shared state: the company's "building".

One store holds the task board, message bus, shared memory (blackboard),
audit log, approval queue, token/cost ledger and run history. It is safe to
use from several agent threads at once.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    result TEXT,
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    parent_id INTEGER,
    assignee TEXT NOT NULL,
    created_by TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    result TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    content TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author TEXT NOT NULL,
    key TEXT NOT NULL,
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    requester TEXT NOT NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL,
    amount_usd REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    decided_by TEXT,
    note TEXT,
    created_at REAL NOT NULL,
    decided_at REAL
);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    role TEXT NOT NULL,
    department TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cost_usd REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    department TEXT NOT NULL,
    description TEXT NOT NULL,
    amount_usd REAL NOT NULL,
    recorded_by TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(run_id);
CREATE INDEX IF NOT EXISTS idx_msgs_recipient ON messages(recipient, is_read);
"""


def _now() -> float:
    return time.time()


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    # -- helpers ---------------------------------------------------------
    def _exec(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            cur = self._db.execute(sql, params)
            self._db.commit()
            return cur.lastrowid

    def _all(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- runs ------------------------------------------------------------
    def create_run(self, goal: str) -> int:
        return self._exec("INSERT INTO runs(goal, created_at) VALUES (?, ?)", (goal, _now()))

    def finish_run(self, run_id: int, status: str, result: str) -> None:
        self._exec("UPDATE runs SET status=?, result=?, finished_at=? WHERE id=?",
                   (status, result, _now(), run_id))

    def get_run(self, run_id: int) -> dict | None:
        return self._one("SELECT * FROM runs WHERE id=?", (run_id,))

    def list_runs(self, limit: int = 20) -> list[dict]:
        return self._all("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))

    # -- tasks -----------------------------------------------------------
    def create_task(self, run_id: int, assignee: str, created_by: str, title: str,
                    description: str, parent_id: int | None = None) -> int:
        t = _now()
        return self._exec(
            "INSERT INTO tasks(run_id, parent_id, assignee, created_by, title, description,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?, 'pending', ?, ?)",
            (run_id, parent_id, assignee, created_by, title, description, t, t))

    def update_task(self, task_id: int, status: str, result: str | None = None) -> None:
        self._exec("UPDATE tasks SET status=?, result=COALESCE(?, result), updated_at=? WHERE id=?",
                   (status, result, _now(), task_id))

    def get_task(self, task_id: int) -> dict | None:
        return self._one("SELECT * FROM tasks WHERE id=?", (task_id,))

    def list_tasks(self, run_id: int | None = None, limit: int = 200) -> list[dict]:
        if run_id is None:
            return self._all("SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,))
        return self._all("SELECT * FROM tasks WHERE run_id=? ORDER BY id", (run_id,))

    # -- message bus -----------------------------------------------------
    def send_message(self, run_id: int | None, sender: str, recipient: str, content: str) -> int:
        return self._exec(
            "INSERT INTO messages(run_id, sender, recipient, content, created_at) VALUES (?,?,?,?,?)",
            (run_id, sender, recipient, content, _now()))

    def read_inbox(self, recipient: str, mark_read: bool = True) -> list[dict]:
        with self._lock:
            rows = self._all(
                "SELECT * FROM messages WHERE recipient=? AND is_read=0 ORDER BY id", (recipient,))
            if mark_read and rows:
                self._db.execute("UPDATE messages SET is_read=1 WHERE recipient=? AND is_read=0",
                                 (recipient,))
                self._db.commit()
            return rows

    def list_messages(self, limit: int = 100) -> list[dict]:
        return self._all("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,))

    # -- shared memory ---------------------------------------------------
    def memory_write(self, author: str, key: str, content: str, tags: str = "") -> int:
        return self._exec(
            "INSERT INTO memory(author, key, content, tags, created_at) VALUES (?,?,?,?,?)",
            (author, key, content, tags, _now()))

    def memory_search(self, query: str, limit: int = 8) -> list[dict]:
        words = [w for w in query.split() if w.strip()][:6] or [""]
        clauses = " OR ".join(["(key LIKE ? OR content LIKE ? OR tags LIKE ?)"] * len(words))
        params: list[Any] = []
        for w in words:
            like = f"%{w}%"
            params += [like, like, like]
        params.append(limit)
        return self._all(f"SELECT * FROM memory WHERE {clauses} ORDER BY id DESC LIMIT ?",
                         tuple(params))

    def list_memory(self, limit: int = 100) -> list[dict]:
        return self._all("SELECT * FROM memory ORDER BY id DESC LIMIT ?", (limit,))

    # -- audit -----------------------------------------------------------
    def audit(self, run_id: int | None, actor: str, action: str, detail: Any) -> None:
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False, default=str)
        self._exec("INSERT INTO audit(run_id, actor, action, detail, created_at) VALUES (?,?,?,?,?)",
                   (run_id, actor, action, detail[:4000], _now()))

    def list_audit(self, limit: int = 200, run_id: int | None = None) -> list[dict]:
        if run_id is None:
            return self._all("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))
        return self._all("SELECT * FROM audit WHERE run_id=? ORDER BY id DESC LIMIT ?",
                         (run_id, limit))

    # -- approvals -------------------------------------------------------
    def create_approval(self, run_id: int | None, requester: str, action: str, details: str,
                        amount_usd: float = 0.0) -> int:
        return self._exec(
            "INSERT INTO approvals(run_id, requester, action, details, amount_usd, created_at)"
            " VALUES (?,?,?,?,?,?)", (run_id, requester, action, details, amount_usd, _now()))

    def decide_approval(self, approval_id: int, approved: bool, decided_by: str,
                        note: str = "") -> bool:
        """Record a decision. Returns False if it was already decided."""
        with self._lock:
            cur = self._db.execute(
                "UPDATE approvals SET status=?, decided_by=?, note=?, decided_at=?"
                " WHERE id=? AND status='pending'",
                ("approved" if approved else "denied", decided_by, note, _now(), approval_id))
            self._db.commit()
            return cur.rowcount == 1

    def get_approval(self, approval_id: int) -> dict | None:
        return self._one("SELECT * FROM approvals WHERE id=?", (approval_id,))

    def list_approvals(self, status: str | None = None, limit: int = 100) -> list[dict]:
        if status:
            return self._all("SELECT * FROM approvals WHERE status=? ORDER BY id DESC LIMIT ?",
                             (status, limit))
        return self._all("SELECT * FROM approvals ORDER BY id DESC LIMIT ?", (limit,))

    # -- usage & money ---------------------------------------------------
    def record_usage(self, run_id: int | None, role: str, department: str, model: str,
                     input_tokens: int, output_tokens: int, cost_usd: float) -> None:
        self._exec(
            "INSERT INTO usage(run_id, role, department, model, input_tokens, output_tokens,"
            " cost_usd, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (run_id, role, department, model, input_tokens, output_tokens, cost_usd, _now()))

    def total_cost(self, run_id: int | None = None) -> float:
        if run_id is None:
            row = self._one("SELECT COALESCE(SUM(cost_usd),0) AS c FROM usage")
        else:
            row = self._one("SELECT COALESCE(SUM(cost_usd),0) AS c FROM usage WHERE run_id=?",
                            (run_id,))
        return float(row["c"]) if row else 0.0

    def usage_by_department(self) -> list[dict]:
        return self._all(
            "SELECT department, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS"
            " output_tokens, SUM(cost_usd) AS cost_usd, COUNT(*) AS calls FROM usage"
            " GROUP BY department ORDER BY cost_usd DESC")

    def record_expense(self, run_id: int | None, department: str, description: str,
                       amount_usd: float, recorded_by: str) -> int:
        return self._exec(
            "INSERT INTO expenses(run_id, department, description, amount_usd, recorded_by,"
            " created_at) VALUES (?,?,?,?,?,?)",
            (run_id, department, description, amount_usd, recorded_by, _now()))

    def list_expenses(self, limit: int = 100) -> list[dict]:
        return self._all("SELECT * FROM expenses ORDER BY id DESC LIMIT ?", (limit,))
