import asyncio

import pytest
from fastapi import HTTPException

from app.api import core


def test_grant_approval_rejects_another_users_task(monkeypatch):
    monkeypatch.setattr(core, "require_user", lambda _authorization: "user-b")
    monkeypatch.setattr(
        core, "load_task",
        lambda _task_id: {"id": "task-1", "owner_id": "user-a"},
    )
    called = False

    async def grant(*args, **kwargs):
        nonlocal called
        called = True
        return "token"

    monkeypatch.setattr(core, "grant_token", grant)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(core.grant_approval("task-1", "approval-1", "Bearer valid"))
    assert exc.value.status_code == 404
    assert called is False


def test_grant_approval_rejects_missing_task(monkeypatch):
    monkeypatch.setattr(core, "require_user", lambda _authorization: "user-a")
    monkeypatch.setattr(core, "load_task", lambda _task_id: None)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(core.grant_approval("missing", "approval-1", "Bearer valid"))
    assert exc.value.status_code == 404


def test_owner_can_grant_approval(monkeypatch):
    monkeypatch.setattr(core, "require_user", lambda _authorization: "user-a")
    monkeypatch.setattr(
        core, "load_task",
        lambda _task_id: {"id": "task-1", "owner_id": "user-a"},
    )

    async def grant(task_id, approval_id, approver_id=None):
        assert task_id == "task-1"
        assert approval_id == "approval-1"
        assert approver_id == "user-a"
        return "one-time-token"

    monkeypatch.setattr(core, "grant_token", grant)

    result = asyncio.run(
        core.grant_approval("task-1", "approval-1", "Bearer valid")
    )
    assert result == {"ok": True, "approval_id": "approval-1", "status": "GRANTED", "token": "one-time-token"}
