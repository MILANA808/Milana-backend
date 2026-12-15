"""Shared, task-scoped, one-time approval primitives for AKSI.

Approval requests are assigned to a specific authenticated approver. The
requester cannot approve their own request, and unrelated authenticated users
cannot grant it. Tokens are action-scoped and consumed once.
"""
from __future__ import annotations
import asyncio, hashlib, secrets
from datetime import datetime, timezone
from typing import Any, Dict
from fastapi import HTTPException
from app.task_store import get as load_task, save as persist_task
_LOCK = asyncio.Lock()

def now() -> str:
    return datetime.now(timezone.utc).isoformat()

def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

def _task(task_id: str) -> Dict[str, Any]:
    task = load_task(task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    return task

async def request_approval(
    task_id: str,
    action: str,
    reason: str = "",
    requester_id: str | None = None,
    assigned_approver_id: str | None = None,
) -> Dict[str, Any]:
    if not requester_id or not assigned_approver_id:
        raise HTTPException(400, "Requester and assigned approver are required")
    if requester_id == assigned_approver_id:
        raise HTTPException(400, "Approval must be assigned to another user")
    async with _LOCK:
        task = _task(task_id)
        approval = {
            "id": "approval-" + secrets.token_hex(8),
            "action": action,
            "reason": reason,
            "status": "PENDING",
            "requested_by": requester_id,
            "assigned_approver_id": assigned_approver_id,
            "created_at": now(),
        }
        task.setdefault("approvals", []).append(approval)
        task["updated_at"] = now()
        persist_task(task)
        return approval

async def grant_approval(
    task_id: str,
    approval_id: str,
    approver_id: str | None = None,
) -> str:
    if not approver_id:
        raise HTTPException(401, "Authenticated approver required")
    async with _LOCK:
        task = _task(task_id)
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
            approval.update({
                "status": "GRANTED",
                "approver_id": approver_id,
                "token_hash": token_hash(token),
                "granted_at": now(),
            })
            task["updated_at"] = now()
            persist_task(task)
            return token
        raise HTTPException(404, "Approval not found")

async def revoke_approval(task_id: str, approval_id: str) -> None:
    async with _LOCK:
        task = _task(task_id)
        for approval in task.get("approvals", []):
            if approval.get("id") == approval_id:
                approval.update({"status": "REVOKED", "token_hash": None, "revoked_at": now()})
                task["updated_at"] = now()
                persist_task(task)
                return
        raise HTTPException(404, "Approval not found")

def public_approvals(task_id: str):
    task = _task(task_id)
    return [
        {k: v for k, v in item.items() if k not in {"token", "token_hash"}}
        for item in task.get("approvals", [])
    ]

async def consume_approval(task_id: str, token: str, action: str = "*") -> Dict[str, Any]:
    """Consume once for this task; when action is supplied it must match exactly."""
    async with _LOCK:
        task = _task(task_id)
        digest = token_hash(token)
        for approval in task.get("approvals", []):
            matches = (
                approval.get("token_hash") == digest
                and approval.get("status") == "GRANTED"
                and (action == "*" or approval.get("action") == action)
            )
            if matches:
                approval.update({"status": "CONSUMED", "consumed_at": now(), "token_hash": None})
                task["updated_at"] = now()
                persist_task(task)
                return approval
        raise HTTPException(403, "Invalid, revoked, already consumed, or action-mismatched approval token")
