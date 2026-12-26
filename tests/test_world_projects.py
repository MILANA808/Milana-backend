"""Tests for owner-scoped, versioned world project storage."""
from pathlib import Path

import pytest

from app import db_sqlite, world_store


@pytest.fixture
def isolated_world_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_sqlite, "DB_PATH", str(Path(tmp_path) / "aksi.sqlite3"))
    world_store.init()


def test_world_project_create_read_and_list_are_owner_scoped(isolated_world_db):
    project = world_store.create("owner-a", "Nebula", "first world", {"seed": 42, "objects": []})
    assert project["version"] == 1
    assert project["snapshot"] == {"seed": 42, "objects": []}
    listed = world_store.list_for_owner("owner-a")
    assert len(listed) == 1
    assert listed[0]["version"] == project["version"]
    assert world_store.list_for_owner("owner-b") == []
    assert world_store.get(project["id"], "owner-b") is None


def test_world_project_updates_create_immutable_versions(isolated_world_db):
    project = world_store.create("owner-a", "Nebula", "", {"seed": 42})
    updated = world_store.update(
        project["id"], "owner-a", 1, "Nebula II", "changed", {"seed": 43}
    )
    assert updated["version"] == 2
    assert updated["snapshot"] == {"seed": 43}
    assert world_store.get_version(project["id"], "owner-a", 1)["snapshot"] == {"seed": 42}
    assert world_store.get_version(project["id"], "owner-a", 2)["snapshot"] == {"seed": 43}


def test_world_project_rejects_stale_updates(isolated_world_db):
    project = world_store.create("owner-a", "Nebula", "", {"seed": 42})
    world_store.update(project["id"], "owner-a", 1, "Nebula II", "", {"seed": 43})
    with pytest.raises(world_store.VersionConflict):
        world_store.update(project["id"], "owner-a", 1, "stale", "", {"seed": 44})


def test_world_project_snapshot_size_and_json_are_bounded(isolated_world_db):
    with pytest.raises(ValueError, match="exceeds"):
        world_store.create("owner-a", "Huge", "", {"data": "x" * (world_store.MAX_SNAPSHOT_BYTES + 1)})
    with pytest.raises(ValueError, match="valid JSON"):
        world_store.create("owner-a", "Invalid", "", {"value": float("nan")})


def test_world_project_limits_are_bounded(isolated_world_db):
    for i in range(3):
        world_store.create("owner-a", f"World {i}", "", {"seed": i})
    assert len(world_store.list_for_owner("owner-a", limit=2)) == 2


def test_world_project_api_uses_authenticated_owner_and_rejects_blank_title(isolated_world_db, monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from app.api import world_projects

    monkeypatch.setattr(world_projects, "require_user", lambda authorization: "owner-a")
    body = world_projects.WorldProjectCreate(title="  ", snapshot={"seed": 7})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(world_projects.create_world_project(body, "Bearer session"))
    assert exc.value.status_code == 422

    body = world_projects.WorldProjectCreate(title="Authenticated world", snapshot={"seed": 7})
    created = asyncio.run(world_projects.create_world_project(body, "Bearer session"))
    assert created["project"]["title"] == "Authenticated world"

    monkeypatch.setattr(world_projects, "require_user", lambda authorization: "owner-b")
    with pytest.raises(HTTPException) as hidden:
        asyncio.run(world_projects.read_world_project(created["project"]["id"], "Bearer other"))
    assert hidden.value.status_code == 404
