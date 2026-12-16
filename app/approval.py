"""Shared, task-scoped, one-time approval primitives for AKSI.

Approval requests are assigned to a specific authenticated approver. State
transitions are serialized by SQLite transactions, including across processes
that share the same database file.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
from datetime import datetime, timezone
from typing import Any, Callable, Dict, TypeVar

from fastapi import HTTPException

from app.task_store import get as load_task, mutate as mutate_task

T = TypeVar("T")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def binding_hash(binding: Dict[str, Any] | None) -> str | None:
    """Hash the exact approved action parameters using deterministic JSON."""
    if binding is None:
        return None
    encoded = json.dumps(
        binding, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _task(task_id: str) -> Dict[str, Any]:
    task = load_task(task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    return task


def _mutate_task(task_id: str, operation: Callable[[Dict[str, Any]], T]) -> T:
    try:
        return mutate_task(task_id, operation)
    except KeyError as exc:
        raise HTTPException(404, "Task not found") from exc


async def request_approval(
    task_id: str,
    action: str,
    reason: str = "",
    requester_id: str | None = None,
    assigned_approver_id: str | None = None,
    binding: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    if not requester_id or not assigned_approver_id:
        raise HTTPException(400, "Requester and assigned approver are required")
    if requester_id == assigned_approver_id:
        raise HTTPException(400, "Approval must be assigned to another user")

    def add_request(task: Dict[str, Any]) -> Dict[str, Any]:
        approval = {
            "id": "approval-" + secrets.token_hex(8),
            "action": action,
            "reason": reason,
            "status": "PENDING",
            "requested_by": requester_id,
            "assigned_approver_id": assigned_approver_id,
            "binding_hash": binding_hash(binding),
            "binding": binding,
            "created_at": now(),
        }
        task.setdefault("approvals", []).append(approval)
        return approval

    return await asyncio.to_thread(_mutate_task, task_id, add_request)


async def grant_approval(
    task_id: str,
    approval_id: str,
    approver_id: str | None = None,
) -> str:
    if not approver_id:
        raise HTTPException(401, "Authenticated approver required")

    def grant(task: Dict[str, Any]) -> str:
        for approval in task.get("approvals", []):
            if approval.get("id") != approval_id:
                continue
            if approval.get("status") != "PENDING":
                raise HTTPException(409, "Approval is not pending")
            if approval.get("requested_by") == approver_id:
                raise HTTPException(403, "Approval requester cannot approve their own request")
            if approval.get("assigned_approver_id") != approver_id:
                raise HTTPException(403, "Caller is not the assigned approver")

            token = "aksi-approval-" + secrets.token_urlsafe(24)
            approval.update(
                {
                    "status": "GRANTED",
                    "approver_id": approver_id,
                    "token_hash": token_hash(token),
                    "granted_at": now(),
                }
            )
            return token
        raise HTTPException(404, "Approval not found")

    return await asyncio.to_thread(_mutate_task, task_id, grant)


async def revoke_approval(task_id: str, approval_id: str) -> None:
    def revoke(task: Dict[str, Any]) -> None:
        for approval in task.get("approvals", []):
            if approval.get("id") != approval_id:
                continue
            if approval.get("status") not in {"PENDING", "GRANTED"}:
                raise HTTPException(409, "Approval can no longer be revoked")
            approval.update({"status": "REVOKED", "token_hash": None, "revoked_at": now()})
            return
        raise HTTPException(404, "Approval not found")

    await asyncio.to_thread(_mutate_task, task_id, revoke)


def public_approvals(task_id: str):
    task = _task(task_id)
    return [
        {key: value for key, value in item.items() if key not in {"token", "token_hash"}}
        for item in task.get("approvals", [])
    ]

def approval_for_assigned_approver(
    task_id: str, approval_id: str, approver_id: str
) -> Dict[str, Any]:
    """Return one approval's review details only to its designated approver."""
    if not approver_id:
        raise HTTPException(401, "Authenticated approver required")
    task = _task(task_id)
    for item in task.get("approvals", []):
        if item.get("id") != approval_id:
            continue
        if item.get("assigned_approver_id") != approver_id:
            raise HTTPException(404, "Approval not found")
        return {
            key: value
            for key, value in item.items()
            if key not in {"token", "token_hash"}
        }
    raise HTTPException(404, "Approval not found")



async def consume_approval(
    task_id: str,
    token: str,
    action: str = "*",
    binding: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Atomically consume one token for its task and, when specified, exact action."""
    digest = token_hash(token)

    def consume(task: Dict[str, Any]) -> Dict[str, Any]:
        for approval in task.get("approvals", []):
            matches = (
                approval.get("token_hash") == digest
                and approval.get("status") == "GRANTED"
                and (action == "*" or approval.get("action") == action)
                and approval.get("binding_hash") == binding_hash(binding)
            )
            if matches:
                approval.update(
                    {
                        "status": "CONSUMED",
                        "consumed_at": now(),
                        "token_hash": None,
                    }
                )
                return approval
        raise HTTPException(
            403,
            "Invalid, revoked, already consumed, or action-mismatched approval token",
        )

    return await asyncio.to_thread(_mutate_task, task_id, consume)
