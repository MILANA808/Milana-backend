"""Owner-scoped AKSI task backup tests."""
import asyncio
from pathlib import Path

import pytest

from app import task_store
from app.api import core


def make_task(task_id, owner_id, status="COMPLETED"):
    return {
        "id": task_id,
        "owner_id": owner_id,
        "goal": "Test backup task",
        "status": status,
        "created_at": "2026-12-01T10:00:00+00:00",
        "updated_at": "2026-12-01T10:01:00+00:00",
        "permissions": {},
        "journal": [],
        "report": {"summary": "done"},
    }


@pytest.fixture
def isolated_task_db(tmp_path, monkeypatch):
    monkeypatch.setattr(task_store, "DB_PATH", Path(tmp_path) / "tasks.sqlite3")
    task_store.init()


def test_export_contains_only_authenticated_owner_tasks(isolated_task_db):
    task_store.save(make_task("aksi-task-0000000000000001", "user-a"))
    task_store.save(make_task("aksi-task-0000000000000002", "user-b"))
    exported = task_store.export_owner("user-a")
    assert [task["id"] for task in exported] == ["aksi-task-0000000000000001"]


def test_restore_binds_owner_and_does_not_auto_run_active_tasks(isolated_task_db):
    source = make_task("aksi-task-0000000000000003", "user-a", status="RUNNING")
    result = task_store.restore_owner("user-b", [source])
    restored = task_store.get(source["id"])
    assert result == {"restored": 1, "skipped_existing": 0}
    assert restored["owner_id"] == "user-b"
    assert restored["status"] == "STOPPED"
    assert restored["stop_requested"] is True
    assert restored["restored_from_status"] == "RUNNING"


def test_restore_skips_existing_owned_tasks_without_overwriting(isolated_task_db):
    task = make_task("aksi-task-0000000000000004", "user-a")
    task_store.save(task)
    edited_backup = {**task, "report": {"summary": "tampered"}}
    result = task_store.restore_owner("user-a", [edited_backup])
    assert result == {"restored": 0, "skipped_existing": 1}
    assert task_store.get(task["id"])["report"]["summary"] == "done"


def test_restore_rebinds_foreign_backup_owner_and_rejects_malformed_ids_atomically(isolated_task_db):
    foreign = make_task("aksi-task-0000000000000005", "user-other")
    result = task_store.restore_owner("user-a", [foreign])
    assert result == {"restored": 1, "skipped_existing": 0}
    assert task_store.get(foreign["id"])["owner_id"] == "user-a"

    good = make_task("aksi-task-0000000000000006", "user-a")
    with pytest.raises(ValueError, match="invalid task ID"):
        task_store.restore_owner("user-a", [good, {**good, "id": "bad-id"}])
    assert task_store.get(good["id"]) is None

def test_backup_api_requires_user_and_validates_format(isolated_task_db, monkeypatch):
    task = make_task("aksi-task-0000000000000007", "user-a")
    task_store.save(task)
    monkeypatch.setattr(core, "require_user", lambda authorization: "user-a")
    exported = asyncio.run(core.export_task_backup("Bearer valid"))
    assert exported["format"] == "AKSI_TASK_BACKUP"
    assert exported["version"] == 1
    assert len(exported["tasks"]) == 1

    body = core.TaskBackupBody(format="wrong", version=1, tasks=[])
    with pytest.raises(Exception) as exc:
        asyncio.run(core.restore_task_backup(body, "Bearer valid"))
    assert getattr(exc.value, "status_code", None) == 400
