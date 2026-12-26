"""Owner-scoped, versioned world-project storage using AKSI's existing SQLite database."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from app import db_sqlite as db

MAX_SNAPSHOT_BYTES = 512 * 1024


class VersionConflict(ValueError):
    """Raised when an update is based on a stale project version."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _serialize_snapshot(snapshot: dict[str, Any]) -> str:
    if not isinstance(snapshot, dict):
        raise ValueError("snapshot must be a JSON object")
    try:
        payload = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("snapshot must contain valid JSON values") from exc
    if len(payload.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
        raise ValueError(f"snapshot exceeds the {MAX_SNAPSHOT_BYTES}-byte limit")
    return payload


def init() -> None:
    with db.connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS world_projects (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                current_version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS world_project_versions (
                project_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (project_id, version)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_world_projects_owner_updated "
            "ON world_projects(owner_id, updated_at DESC)"
        )


def create(owner_id: str, title: str, description: str, snapshot: dict[str, Any]) -> dict:
    if not owner_id:
        raise ValueError("owner_id is required")
    payload = _serialize_snapshot(snapshot)
    project_id = "world-" + uuid.uuid4().hex
    timestamp = _now()
    init()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO world_projects(id, owner_id, title, description, current_version, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?)",
            (project_id, str(owner_id), title, description, timestamp, timestamp),
        )
        conn.execute(
            "INSERT INTO world_project_versions(project_id, version, snapshot_json, created_at) VALUES (?, 1, ?, ?)",
            (project_id, payload, timestamp),
        )
    return get(project_id, str(owner_id))


def list_for_owner(owner_id: str, limit: int = 50) -> list[dict]:
    if not owner_id:
        raise ValueError("owner_id is required")
    safe_limit = max(1, min(int(limit), 100))
    init()
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, title, description, current_version AS version, created_at, updated_at "
            "FROM world_projects WHERE owner_id = ? ORDER BY updated_at DESC LIMIT ?",
            (str(owner_id), safe_limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get(project_id: str, owner_id: str) -> dict | None:
    init()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id, owner_id, title, description, current_version, created_at, updated_at "
            "FROM world_projects WHERE id = ? AND owner_id = ?",
            (project_id, str(owner_id)),
        ).fetchone()
        if row is None:
            return None
        version = conn.execute(
            "SELECT snapshot_json, created_at FROM world_project_versions "
            "WHERE project_id = ? AND version = ?",
            (project_id, row["current_version"]),
        ).fetchone()
    if version is None:
        raise RuntimeError("world project version record is missing")
    result = dict(row)
    result["version"] = int(row["current_version"])
    result["snapshot"] = json.loads(version["snapshot_json"])
    result["version_created_at"] = version["created_at"]
    return result


def get_version(project_id: str, owner_id: str, version_number: int) -> dict | None:
    init()
    with db.connect() as conn:
        owned = conn.execute(
            "SELECT id FROM world_projects WHERE id = ? AND owner_id = ?",
            (project_id, str(owner_id)),
        ).fetchone()
        if owned is None:
            return None
        row = conn.execute(
            "SELECT snapshot_json, created_at FROM world_project_versions "
            "WHERE project_id = ? AND version = ?",
            (project_id, int(version_number)),
        ).fetchone()
    if row is None:
        return None
    return {
        "project_id": project_id,
        "version": int(version_number),
        "snapshot": json.loads(row["snapshot_json"]),
        "created_at": row["created_at"],
    }


def update(
    project_id: str,
    owner_id: str,
    expected_version: int,
    title: str,
    description: str,
    snapshot: dict[str, Any],
) -> dict | None:
    if expected_version < 1:
        raise ValueError("expected_version must be positive")
    payload = _serialize_snapshot(snapshot)
    timestamp = _now()
    init()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT current_version FROM world_projects WHERE id = ? AND owner_id = ?",
            (project_id, str(owner_id)),
        ).fetchone()
        if row is None:
            return None
        current = int(row["current_version"])
        if current != expected_version:
            raise VersionConflict(f"version conflict: expected {expected_version}, current {current}")
        next_version = current + 1
        changed = conn.execute(
            "UPDATE world_projects SET title = ?, description = ?, current_version = ?, updated_at = ? "
            "WHERE id = ? AND owner_id = ? AND current_version = ?",
            (title, description, next_version, timestamp, project_id, str(owner_id), current),
        ).rowcount
        if changed != 1:
            raise VersionConflict("project changed during update; reload and retry")
        conn.execute(
            "INSERT INTO world_project_versions(project_id, version, snapshot_json, created_at) "
            "VALUES (?, ?, ?, ?)",
            (project_id, next_version, payload, timestamp),
        )
    return get(project_id, str(owner_id))
