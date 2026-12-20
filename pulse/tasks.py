"""Persistent SQLite task & checkpoint store for long-running Pulse tasks and mid-task steering."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from .config import get_config_dir


def get_tasks_db_path() -> Path:
    return get_config_dir() / "tasks.db"


class TaskStore:
    """Thread-safe local SQLite repository for tasks, step checkpoints, and mid-run steering."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._path = db_path or get_tasks_db_path()
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary TEXT DEFAULT '',
                    current_step INTEGER DEFAULT 0,
                    max_steps INTEGER DEFAULT 15,
                    resumable INTEGER DEFAULT 0,
                    provider TEXT DEFAULT '',
                    model TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS task_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    step INTEGER NOT NULL,
                    thought TEXT DEFAULT '',
                    action_summary TEXT DEFAULT '',
                    action_json TEXT DEFAULT '',
                    route_json TEXT DEFAULT '',
                    screen_changed INTEGER DEFAULT 1,
                    status TEXT DEFAULT 'ok',
                    created_at REAL NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS task_steers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    instruction TEXT NOT NULL,
                    applied INTEGER DEFAULT 0,
                    created_at REAL NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );
                """
            )
            conn.execute("PRAGMA foreign_keys = ON;")

    def create_task(
        self,
        goal: str,
        mode: str,
        max_steps: int,
        provider: str = "",
        model: str = "",
    ) -> str:
        tid = f"task-{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO tasks (id, goal, mode, status, summary, current_step, max_steps, resumable, provider, model, created_at, updated_at)
                VALUES (?, ?, ?, 'running', '', 0, ?, 0, ?, ?, ?, ?)
                """,
                (tid, goal, mode, int(max_steps), provider, model, now, now),
            )
            conn.commit()
        return tid

    def update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        summary: str | None = None,
        current_step: int | None = None,
        resumable: bool | None = None,
    ) -> None:
        fields: list[str] = ["updated_at = ?"]
        vals: list[Any] = [time.time()]
        if status is not None:
            fields.append("status = ?")
            vals.append(status)
        if summary is not None:
            fields.append("summary = ?")
            vals.append(summary[:1200])
        if current_step is not None:
            fields.append("current_step = ?")
            vals.append(int(current_step))
        if resumable is not None:
            fields.append("resumable = ?")
            vals.append(1 if resumable else 0)
        vals.append(task_id)
        with self._lock, closing(self._connect()) as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?", vals)
            conn.commit()

    def add_step(
        self,
        task_id: str,
        step: int,
        thought: str = "",
        action_summary: str = "",
        action: dict[str, Any] | None = None,
        route: dict[str, Any] | None = None,
        screen_changed: bool = True,
        status: str = "ok",
    ) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO task_steps (task_id, step, thought, action_summary, action_json, route_json, screen_changed, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    int(step),
                    (thought or "")[:600],
                    (action_summary or "")[:400],
                    json.dumps(action or {}),
                    json.dumps(route or {}),
                    1 if screen_changed else 0,
                    status,
                    time.time(),
                ),
            )
            conn.execute(
                "UPDATE tasks SET current_step = ?, updated_at = ? WHERE id = ?",
                (int(step), time.time(), task_id),
            )
            conn.commit()

    def add_steer(self, task_id: str, instruction: str) -> int:
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute(
                "INSERT INTO task_steers (task_id, instruction, applied, created_at) VALUES (?, ?, 0, ?)",
                (task_id, instruction.strip(), time.time()),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    def mark_steers_applied(self, task_id: str) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.execute("UPDATE task_steers SET applied = 1 WHERE task_id = ? AND applied = 0", (task_id,))
            conn.commit()

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not row:
                return None
            steps = conn.execute(
                "SELECT step, thought, action_summary, screen_changed, status, created_at FROM task_steps WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
            steers = conn.execute(
                "SELECT instruction, applied, created_at FROM task_steers WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            ).fetchall()
            data = dict(row)
            data["resumable"] = bool(data.get("resumable"))
            data["steps"] = [dict(s) for s in steps]
            data["steers"] = [dict(s) for s in steers]
            return data

    def list_tasks(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY updated_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["resumable"] = bool(d.get("resumable"))
                out.append(d)
            return out

    def delete_task(self, task_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn:
            conn.execute("PRAGMA foreign_keys = ON;")
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            conn.commit()
            return cur.rowcount > 0
