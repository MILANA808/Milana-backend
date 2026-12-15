import asyncio
import pytest
from fastapi import HTTPException

import app.approval as approval
import app.api.core as core


def test_only_assigned_second_party_can_grant(monkeypatch):
    task = {"id": "task-1", "approvals": []}
    monkeypatch.setattr(approval, "_task", lambda _task_id: task)
    monkeypatch.setattr(approval, "persist_task", lambda _task: None)

    request = asyncio.run(approval.request_approval(
        "task-1",
        "browser.click",
        "test action",
        requester_id="user-a",
        assigned_approver_id="user-b",
    ))

    with pytest.raises(HTTPException) as requester_error:
        asyncio.run(approval.grant_approval(
            "task-1", request["id"], approver_id="user-a"
        ))
    assert requester_error.value.status_code == 403

    with pytest.raises(HTTPException) as unrelated_user_error:
        asyncio.run(approval.grant_approval(
            "task-1", request["id"], approver_id="user-c"
        ))
    assert unrelated_user_error.value.status_code == 403

    token = asyncio.run(approval.grant_approval(
        "task-1", request["id"], approver_id="user-b"
    ))
    assert token.startswith("aksi-approval-")
    assert task["approvals"][0]["approver_id"] == "user-b"


def test_approval_request_requires_distinct_requester_and_approver(monkeypatch):
    task = {"id": "task-1", "approvals": []}
    monkeypatch.setattr(approval, "_task", lambda _task_id: task)
    monkeypatch.setattr(approval, "persist_task", lambda _task: None)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(approval.request_approval(
            "task-1",
            "browser.click",
            requester_id="user-a",
            assigned_approver_id="user-a",
        ))
    assert exc.value.status_code == 400
    assert task["approvals"] == []


def test_api_grant_uses_authenticated_identity_as_approver(monkeypatch):
    called = []
    monkeypatch.setattr(core, "require_user", lambda _authorization: "user-b")

    async def issue_token(task_id, approval_id, approver_id):
        called.append((task_id, approval_id, approver_id))
        return "issued-token"

    monkeypatch.setattr(core, "grant_token", issue_token)

    result = asyncio.run(core.grant_approval("task-1", "approval-1", "Bearer test"))

    assert called == [("task-1", "approval-1", "user-b")]
    assert result == {
        "ok": True,
        "approval_id": "approval-1",
        "status": "GRANTED",
        "token": "issued-token",
    }


def test_approval_token_is_action_scoped_and_single_use(monkeypatch):
    task = {"id": "task-2", "approvals": []}
    monkeypatch.setattr(approval, "_task", lambda _task_id: task)
    monkeypatch.setattr(approval, "persist_task", lambda _task: None)

    request = asyncio.run(approval.request_approval(
        "task-2",
        "browser.click",
        requester_id="owner",
        assigned_approver_id="reviewer",
    ))
    token = asyncio.run(approval.grant_approval(
        "task-2", request["id"], approver_id="reviewer"
    ))

    with pytest.raises(HTTPException) as wrong_action:
        asyncio.run(approval.consume_approval("task-2", token, "browser.type"))
    assert wrong_action.value.status_code == 403

    consumed = asyncio.run(approval.consume_approval("task-2", token, "browser.click"))
    assert consumed["status"] == "CONSUMED"

    with pytest.raises(HTTPException) as replay:
        asyncio.run(approval.consume_approval("task-2", token, "browser.click"))
    assert replay.value.status_code == 403


def test_public_approvals_never_expose_token_material(monkeypatch):
    task = {
        "id": "task-3",
        "approvals": [{
            "id": "approval-1",
            "status": "GRANTED",
            "token_hash": "sensitive-hash",
            "token": "sensitive-raw-token",
            "assigned_approver_id": "reviewer",
        }],
    }
    monkeypatch.setattr(approval, "_task", lambda _task_id: task)

    result = approval.public_approvals("task-3")
    assert result == [{
        "id": "approval-1",
        "status": "GRANTED",
        "assigned_approver_id": "reviewer",
    }]
