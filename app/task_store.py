"""Durable SQLite task store for AKSI Infinity/Core."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TypeVar

DB_PATH = Path(os.getenv("AKSI_TASK_DB", "data/aksi_tasks.sqlite3"))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
TERMINAL = {"COMPLETED", "FAILED", "STOPPED", "NEEDS_PERMISSION"}
RECOVERABLE = {"CREATED", "PLANNING", "RESEARCHING", "ANALYZING", "VERIFYING", "RUNNING"}
T = TypeVar("T")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conn() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=30000")
    return connection


def init() -> None:
    connection = _conn()
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL)"
        )
        connection.execute("CREATE INDEX IF NOT EXISTS idx_tasks_updated ON tasks(updated_at DESC)")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)")
        connection.commit()
    finally:
        connection.close()


def save(task: Dict[str, Any]) -> None:
    """Persist a task without overwriting approval transitions made by mutate().

    Worker code may hold an older in-memory task snapshot while approval routes
    update the same row transactionally. Merge approval records under the same
    SQLite write lock: persisted records win for existing IDs, while genuinely
    new records in the incoming snapshot remain available for import/test setup.
    """
    connection = _conn()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT payload FROM tasks WHERE id=?", (task["id"],)
        ).fetchone()
        if row is not None:
            persisted = json.loads(row["payload"])
            persisted_approvals = persisted.get("approvals", [])
            incoming_approvals = task.get("approvals", [])
            merged = list(persisted_approvals)
            known_ids = {
                item.get("id")
                for item in persisted_approvals
                if isinstance(item, dict) and item.get("id") is not None
            }
            for item in incoming_approvals:
                if not isinstance(item, dict) or item.get("id") not in known_ids:
                    merged.append(item)
            task["approvals"] = merged

        task["updated_at"] = task.get("updated_at") or _now()
        connection.execute(
            "INSERT INTO tasks(id,created_at,updated_at,status,payload) VALUES(?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at,status=excluded.status,payload=excluded.payload",
            (
                task["id"],
                task["created_at"],
                task["updated_at"],
                task["status"],
                json.dumps(task, ensure_ascii=False),
            ),
        )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def get(task_id: str) -> Optional[Dict[str, Any]]:
    with _conn() as connection:
        row = connection.execute("SELECT payload FROM tasks WHERE id=?", (task_id,)).fetchone()
    return json.loads(row["payload"]) if row else None


def mutate(task_id: str, operation: Callable[[Dict[str, Any]], T]) -> T:
    """Atomically read, modify, and persist one task across processes sharing this SQLite file."""
    connection = _conn()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT payload FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)

        task = json.loads(row["payload"])
        result = operation(task)
        updated_at = _now()
        task["updated_at"] = updated_at
        cursor = connection.execute(
            "UPDATE tasks SET updated_at=?, status=?, payload=? WHERE id=?",
            (
                updated_at,
                task["status"],
                json.dumps(task, ensure_ascii=False),
                task_id,
            ),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Atomic task update did not affect exactly one row")
        connection.commit()
        return result
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def list_recent(limit: int = 20) -> List[Dict[str, Any]]:
    with _conn() as connection:
        rows = connection.execute(
            "SELECT payload FROM tasks ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        ).fetchall()
    return [json.loads(row["payload"]) for row in rows]


def list_active(limit: int = 100) -> List[Dict[str, Any]]:
    with _conn() as connection:
        rows = connection.execute(
            "SELECT payload FROM tasks WHERE status NOT IN "
            "('COMPLETED','FAILED','STOPPED','NEEDS_PERMISSION') "
            "ORDER BY updated_at ASC LIMIT ?",
            (max(1, min(limit, 500)),),
        ).fetchall()
    return [json.loads(row["payload"]) for row in rows]


def mark_recoverable() -> List[Dict[str, Any]]:
    """Convert interrupted work to RECOVERABLE after a process restart."""
    active = list_active()
    for task in active:
        if task.get("status") in TERMINAL:
            continue
        task["status"] = "RECOVERABLE"
        task["stop_requested"] = False
        task.setdefault("journal", []).append(
            {
                "at": _now(),
                "message": "Runtime restarted; task queued for recovery.",
                "status": "recoverable",
            }
        )
        task["updated_at"] = _now()
        save(task)
    return active


def delete(task_id: str) -> None:
    with _conn() as connection:
        connection.execute("DELETE FROM tasks WHERE id=?", (task_id,))


def export_owner(owner_id: str, limit: int = 500) -> List[Dict[str, Any]]:
    """Return a bounded snapshot containing only tasks owned by one user."""
    if not owner_id:
        raise ValueError("owner_id is required")
    safe_limit = max(1, min(int(limit), 500))
    with _conn() as connection:
        rows = connection.execute("SELECT payload FROM tasks ORDER BY updated_at DESC").fetchall()
    owned = []
    for row in rows:
        task = json.loads(row["payload"])
        if str(task.get("owner_id") or "") == str(owner_id):
            owned.append(task)
            if len(owned) >= safe_limit:
                break
    return list(reversed(owned))


def restore_owner(owner_id: str, tasks: List[Dict[str, Any]]) -> Dict[str, int]:
    """Restore validated task snapshots without overwriting existing IDs or re-running work."""
    import copy
    import re

    if not owner_id:
        raise ValueError("owner_id is required")
    if not isinstance(tasks, list) or len(tasks) > 500:
        raise ValueError("backup must contain at most 500 tasks")

    allowed_statuses = {
        "CREATED",
        "PLANNING",
        "RESEARCHING",
        "ANALYZING",
        "VERIFYING",
        "RUNNING",
        "COMPLETED",
        "FAILED",
        "STOPPED",
        "NEEDS_PERMISSION",
        "RECOVERABLE",
    }
    validated = []
    seen = set()
    for item in tasks:
        if not isinstance(item, dict):
            raise ValueError("each backup task must be an object")
        task = copy.deepcopy(item)
        task_id = task.get("id")
        if not isinstance(task_id, str) or not re.fullmatch(r"aksi-task-[0-9a-f]{16}", task_id):
            raise ValueError("backup contains an invalid task ID")
        if task_id in seen:
            raise ValueError("backup contains duplicate task IDs")
        seen.add(task_id)
        # Backup owner metadata is untrusted; bind imported tasks to the authenticated user.
        if not isinstance(task.get("goal"), str) or not (3 <= len(task["goal"]) <= 10000):
            raise ValueError("backup contains an invalid task goal")
        if not isinstance(task.get("created_at"), str) or not isinstance(task.get("updated_at"), str):
            raise ValueError("backup contains invalid task timestamps")
        status = task.get("status")
        if status not in allowed_statuses:
            raise ValueError("backup contains an unsupported task status")
        task["owner_id"] = str(owner_id)
        task.pop("_started_epoch", None)
        if status not in TERMINAL:
            task["restored_from_status"] = status
            task["status"] = "STOPPED"
            task["stop_requested"] = True
            journal = task.get("journal")
            if not isinstance(journal, list):
                journal = []
            journal.append(
                {
                    "at": _now(),
                    "message": "Restored from backup as a stopped archive; it will not execute automatically.",
                    "status": "restored_archive",
                }
            )
            task["journal"] = journal
        task["updated_at"] = _now()
        validated.append(task)

    restored = 0
    skipped = 0
    with _conn() as connection:
        for task in validated:
            existing = connection.execute(
                "SELECT payload FROM tasks WHERE id=?", (task["id"],)
            ).fetchone()
            if existing:
                current = json.loads(existing["payload"])
                if str(current.get("owner_id") or "") != str(owner_id):
                    raise ValueError("task ID collision with a different owner")
                skipped += 1
                continue
            connection.execute(
                "INSERT INTO tasks(id,created_at,updated_at,status,payload) VALUES(?,?,?,?,?)",
                (
                    task["id"],
                    task["created_at"],
                    task["updated_at"],
                    task["status"],
                    json.dumps(task, ensure_ascii=False),
                ),
            )
            restored += 1
    return {"restored": restored, "skipped_existing": skipped}
