"""Opt-in integration test for PostgreSQL-backed AKSI stores."""
from __future__ import annotations

import os
import time
import uuid

import pytest


def test_postgres_backed_auth_world_tasks_and_dialogue_memory(monkeypatch):
    url = os.getenv("AKSI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("AKSI_TEST_DATABASE_URL is not configured")
    monkeypatch.setenv("AKSI_DATABASE_URL", url)

    from app import db_sqlite, task_store, world_store
    from app.core import memory

    db_sqlite.init_db()
    world_store.init()
    task_store.init()
    memory.init()

    suffix = uuid.uuid4().hex[:12]
    username = f"pg-{suffix}"
    user = db_sqlite.register_user(username, "correct-horse-battery")
    assert db_sqlite.login_user(username, "correct-horse-battery")["id"] == user["id"]
    with pytest.raises(ValueError, match="username taken"):
        db_sqlite.register_user(username, "another-password")

    with db_sqlite.connect() as connection:
        timestamp_type = connection.execute(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'auth_sessions' AND column_name = 'expires_at'"
        ).fetchone()["data_type"]
    assert timestamp_type == "double precision"

    token = f"pg-session-{suffix}"
    db_sqlite.create_session(user["id"], token, time.time() + 60)
    assert db_sqlite.get_session_user(token) == user["id"]

    project = world_store.create(user["id"], "Postgres integration", "", {"check": suffix})
    assert world_store.get(project["id"], user["id"])["snapshot"] == {"check": suffix}

    task_id = f"aksi-task-{suffix}0000"
    task = {
        "id": task_id,
        "created_at": "2026-12-27T00:00:00+00:00",
        "updated_at": "2026-12-27T00:00:00+00:00",
        "status": "CREATED",
        "goal": "PostgreSQL adapter integration check",
        "owner_id": user["id"],
    }
    task_store.save(task)
    assert task_store.get(task_id)["owner_id"] == user["id"]

    session_id = f"pg-integration-{suffix}"
    memory.append(session_id, "user", "adapter-ok")
    assert memory.history(session_id)[0]["content"] == "adapter-ok"
    assert memory.stats()["messages"] >= 1

    memory.clear(session_id)
    task_store.delete(task_id)
    db_sqlite.revoke_session(token)
