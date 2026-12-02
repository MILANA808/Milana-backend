"""Authentication and ownership checks for task-scoped API routes."""
from __future__ import annotations

from typing import Optional

from fastapi import Header, HTTPException
from app import db_sqlite as db


def require_user(authorization: Optional[str] = Header(None)) -> str:
    """Resolve an existing login session; fail closed for anonymous requests."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    user_id = db.get_session_user(token)
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    return str(user_id)


def require_task_owner(task: dict, user_id: str) -> None:
    if not task or str(task.get("owner_id") or "") != str(user_id):
        # Do not reveal whether another user's task exists.
        raise HTTPException(status_code=404, detail="Task not found")
