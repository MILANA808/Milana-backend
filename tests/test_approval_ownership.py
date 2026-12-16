import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

import app.approval as approval
import app.api.core as core
import app.task_store as task_store


def seed_task(monkeypatch, tmp_path, task_id="task-1"):
    monkeypatch.setattr(task_store, "DB_PATH", tmp_path / "tasks.sqlite3")
    task_store.init()
    task_store.save(
        {
            "id": task_id,
            "created_at": "2026-12-15T00:00:00+00:00",
            "updated_at": "2026-12-15T00:00:00+00:00",
            "status": "RUNNING",
            "approvals": [],
        }
    )
    return task_id


def run_concurrently(*operations):
    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        futures = [pool.submit(asyncio.run, operation) for operation in operations]
        results = []
        for future in futures:
            try:
                results.append(future.result())
            except HTTPException as exc:
                results.append(exc.status_code)
    return results


def test_only_assigned_second_party_can_grant(monkeypatch, tmp_path):
    task_id = seed_task(monkeypatch, tmp_path)
    request = asyncio.run(
        approval.request_approval(
            task_id,
            "browser.click",
            "test action",
            requester_id="user-a",
            assigned_approver_id="user-b",
        )
    )

    with pytest.raises(HTTPException) as requester_error:
        asyncio.run(approval.grant_approval(task_id, request["id"], approver_id="user-a"))
    assert requester_error.value.status_code == 403

    with pytest.raises(HTTPException) as unrelated_user_error:
        asyncio.run(approval.grant_approval(task_id, request["id"], approver_id="user-c"))
    assert unrelated_user_error.value.status_code == 403

    token = asyncio.run(approval.grant_approval(task_id, request["id"], approver_id="user-b"))
    assert token.startswith("aksi-approval-")
    assert task_store.get(task_id)["approvals"][0]["approver_id"] == "user-b"


def test_approval_request_requires_distinct_requester_and_approver(monkeypatch, tmp_path):
    task_id = seed_task(monkeypatch, tmp_path)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            approval.request_approval(
                task_id,
                "browser.click",
                requester_id="user-a",
                assigned_approver_id="user-a",
            )
        )
    assert exc.value.status_code == 400
    assert task_store.get(task_id)["approvals"] == []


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


def test_approval_token_is_action_scoped_and_single_use(monkeypatch, tmp_path):
    task_id = seed_task(monkeypatch, tmp_path, "task-2")
    request = asyncio.run(
        approval.request_approval(
            task_id,
            "browser.click",
            requester_id="owner",
            assigned_approver_id="reviewer",
        )
    )
    token = asyncio.run(
        approval.grant_approval(task_id, request["id"], approver_id="reviewer")
    )

    with pytest.raises(HTTPException) as wrong_action:
        asyncio.run(approval.consume_approval(task_id, token, "browser.type"))
    assert wrong_action.value.status_code == 403

    consumed = asyncio.run(approval.consume_approval(task_id, token, "browser.click"))
    assert consumed["status"] == "CONSUMED"

    with pytest.raises(HTTPException) as replay:
        asyncio.run(approval.consume_approval(task_id, token, "browser.click"))
    assert replay.value.status_code == 403


def test_public_approvals_never_expose_token_material(monkeypatch, tmp_path):
    task_id = seed_task(monkeypatch, tmp_path, "task-3")
    task = task_store.get(task_id)
    task["approvals"] = [
        {
            "id": "approval-1",
            "status": "GRANTED",
            "token_hash": "sensitive-hash",
            "token": "sensitive-raw-token",
            "assigned_approver_id": "reviewer",
        }
    ]
    task_store.save(task)

    result = approval.public_approvals(task_id)
    assert result == [
        {
            "id": "approval-1",
            "status": "GRANTED",
            "assigned_approver_id": "reviewer",
        }
    ]


def test_concurrent_grants_issue_exactly_one_token(monkeypatch, tmp_path):
    task_id = seed_task(monkeypatch, tmp_path, "task-4")
    request = asyncio.run(
        approval.request_approval(
            task_id,
            "browser.click",
            requester_id="owner",
            assigned_approver_id="reviewer",
        )
    )

    results = run_concurrently(
        approval.grant_approval(task_id, request["id"], approver_id="reviewer"),
        approval.grant_approval(task_id, request["id"], approver_id="reviewer"),
    )
    tokens = [result for result in results if isinstance(result, str)]
    conflicts = [result for result in results if result == 409]
    assert len(tokens) == 1
    assert len(conflicts) == 1
    assert task_store.get(task_id)["approvals"][0]["status"] == "GRANTED"


def test_concurrent_consumption_succeeds_exactly_once(monkeypatch, tmp_path):
    task_id = seed_task(monkeypatch, tmp_path, "task-5")
    request = asyncio.run(
        approval.request_approval(
            task_id,
            "browser.click",
            requester_id="owner",
            assigned_approver_id="reviewer",
        )
    )
    token = asyncio.run(
        approval.grant_approval(task_id, request["id"], approver_id="reviewer")
    )

    results = run_concurrently(
        approval.consume_approval(task_id, token, "browser.click"),
        approval.consume_approval(task_id, token, "browser.click"),
    )
    successes = [result for result in results if isinstance(result, dict)]
    rejections = [result for result in results if result == 403]
    assert len(successes) == 1
    assert len(rejections) == 1
    assert task_store.get(task_id)["approvals"][0]["status"] == "CONSUMED"


def test_missing_task_is_not_created_by_approval_operation(monkeypatch, tmp_path):
    monkeypatch.setattr(task_store, "DB_PATH", tmp_path / "tasks.sqlite3")
    task_store.init()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            approval.request_approval(
                "missing-task",
                "browser.click",
                requester_id="owner",
                assigned_approver_id="reviewer",
            )
        )
    assert exc.value.status_code == 404
    assert task_store.get("missing-task") is None


def test_stale_task_save_preserves_concurrent_approval_transition(monkeypatch, tmp_path):
    task_id = seed_task(monkeypatch, tmp_path, "task-stale-save")
    stale_snapshot = task_store.get(task_id)

    request = asyncio.run(
        approval.request_approval(
            task_id,
            "browser.click",
            requester_id="owner",
            assigned_approver_id="reviewer",
        )
    )
    token = asyncio.run(
        approval.grant_approval(task_id, request["id"], approver_id="reviewer")
    )

    # Simulate the worker persisting a pre-approval in-memory snapshot.
    stale_snapshot["status"] = "ANALYZING"
    task_store.save(stale_snapshot)

    persisted = task_store.get(task_id)
    assert persisted["approvals"][0]["status"] == "GRANTED"
    assert persisted["approvals"][0]["token_hash"] == approval.token_hash(token)

    consumed = asyncio.run(
        approval.consume_approval(task_id, token, "browser.click")
    )
    assert consumed["status"] == "CONSUMED"


def test_concurrent_revoke_and_consume_have_one_atomic_winner(monkeypatch, tmp_path):
    task_id = seed_task(monkeypatch, tmp_path, "task-revoke-consume-race")
    request = asyncio.run(
        approval.request_approval(
            task_id,
            "browser.click",
            requester_id="owner",
            assigned_approver_id="reviewer",
        )
    )
    token = asyncio.run(
        approval.grant_approval(task_id, request["id"], approver_id="reviewer")
    )

    results = run_concurrently(
        approval.revoke_approval(task_id, request["id"]),
        approval.consume_approval(task_id, token, "browser.click"),
    )
    final_status = task_store.get(task_id)["approvals"][0]["status"]

    if final_status == "REVOKED":
        assert results.count(None) == 1
        assert 403 in results
    else:
        assert final_status == "CONSUMED"
        assert isinstance(results[1], dict)
        assert 409 in results
