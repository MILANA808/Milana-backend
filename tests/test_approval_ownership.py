import asyncio
import pytest
from fastapi import HTTPException

import app.approval as approval
import app.api.core as core


def test_requester_cannot_grant_own_approval(monkeypatch):
    task = {"id": "task-1", "approvals": []}
    monkeypatch.setattr(approval, "_task", lambda _task_id: task)
    monkeypatch.setattr(approval, "persist_task", lambda _task: None)

    request = asyncio.run(approval.request_approval(
        "task-1", "browser.click", "test action", requester_id="user-a"
    ))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(approval.grant_approval(
            "task-1", request["id"], approver_id="user-a"
        ))
    assert exc.value.status_code == 403

    token = asyncio.run(approval.grant_approval(
        "task-1", request["id"], approver_id="user-b"
    ))
    assert token.startswith("aksi-approval-")
    assert task["approvals"][0]["approver_id"] == "user-b"


def test_api_grant_rejects_non_owner_before_granting(monkeypatch):
    task = {"id": "task-1", "owner_id": "owner-a"}
    called = []

    monkeypatch.setattr(core, "require_user", lambda _authorization: "user-b")
    monkeypatch.setattr(core, "load_task", lambda _task_id: task)

    async def forbidden_grant(*_args, **_kwargs):
        called.append(True)
        return "must-not-be-issued"

    monkeypatch.setattr(core, "grant_token", forbidden_grant)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(core.grant_approval("task-1", "approval-1", "Bearer test"))

    assert exc.value.status_code == 404
    assert called == []


def test_api_grant_allows_task_owner_to_reach_approval_service(monkeypatch):
    task = {"id": "task-1", "owner_id": "user-a"}
    monkeypatch.setattr(core, "require_user", lambda _authorization: "user-a")
    monkeypatch.setattr(core, "load_task", lambda _task_id: task)

    async def issue_token(task_id, approval_id, approver_id):
        assert (task_id, approval_id, approver_id) == ("task-1", "approval-1", "user-a")
        return "issued-token"

    monkeypatch.setattr(core, "grant_token", issue_token)

    result = asyncio.run(core.grant_approval("task-1", "approval-1", "Bearer test"))

    assert result == {
        "ok": True,
        "approval_id": "approval-1",
        "status": "GRANTED",
        "token": "issued-token",
    }
