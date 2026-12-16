"""AKSI Core control plane: runtime, live events, approvals."""
from __future__ import annotations
import asyncio, importlib, json
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Header
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from app.api.route_auth import require_user, require_task_owner
from app.task_store import get as load_task, export_owner as export_owned_tasks, restore_owner as restore_owned_tasks
from app.approval import request_approval as create_approval, grant_approval as grant_token, revoke_approval as revoke_token, public_approvals, approval_for_assigned_approver, consume_approval
router=APIRouter(prefix="/api/core",tags=["AKSI Core"])
MODULES=["aksi.api","app.api_phase1","app.api.chat","app.api.admin","app.api.identity","app.api.agents","app.api.web_agent","app.api.browser_agent","app.api.core"]
def now(): return datetime.now(timezone.utc).isoformat()
class TaskBackupBody(BaseModel):
    format: str = Field(max_length=40)
    version: int
    tasks: list[dict] = Field(max_length=500)


class ApprovalRequest(BaseModel):
    action: str = Field(min_length=1, max_length=100)
    reason: str = Field(default="", max_length=1000)
    approver_id: str = Field(min_length=1, max_length=128)

class ApprovalUse(BaseModel):
    token: str = Field(min_length=16, max_length=200)

@router.get("/runtime")
async def runtime():
    worker="unknown"
    try:
        from app.api.web_agent import WORKER_TASK
        worker="running" if WORKER_TASK and not WORKER_TASK.done() else "stopped"
    except Exception: pass
    return {"ok":True,"name":"AKSI Core","protocol":"AKSI-VAI/1","architecture":["identity","memory","model","tools","policy","evidence","decision","receipt"],"task_states":["CREATED","PLANNING","RESEARCHING","ANALYZING","VERIFYING","COMPLETED","FAILED","STOPPED","NEEDS_PERMISSION","RECOVERABLE"],"external_actions":"approval_required","chain_of_thought":"not_exposed","worker":worker,"timestamp":now()}

@router.get("/diagnostics/modules")
async def diagnostics_modules():
    result={}
    for name in MODULES:
        try:
            module=importlib.import_module(name); result[name]={"ok":True,"router":hasattr(module,"router")}
        except Exception as exc: result[name]={"ok":False,"error_type":type(exc).__name__,"error":str(exc)[:500]}
    return {"ok":all(item["ok"] for item in result.values()),"modules":result}

@router.get("/tasks/backup/export")
async def export_task_backup(authorization: str | None = Header(None)):
    """Export task records for the authenticated user only."""
    user_id = require_user(authorization)
    tasks = export_owned_tasks(user_id, limit=500)
    payload = {"format": "AKSI_TASK_BACKUP", "version": 1, "exported_at": now(), "tasks": tasks}
    if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > 8_000_000:
        raise HTTPException(status_code=413, detail="Task backup exceeds the 8 MB export limit")
    return payload

@router.post("/tasks/backup/restore")
async def restore_task_backup(body: TaskBackupBody, authorization: str | None = Header(None)):
    """Restore a task archive without overwriting existing tasks or auto-running work."""
    user_id = require_user(authorization)
    if body.format != "AKSI_TASK_BACKUP" or body.version != 1:
        raise HTTPException(status_code=400, detail="Unsupported AKSI task backup format")
    if len(json.dumps(body.model_dump(), ensure_ascii=False).encode("utf-8")) > 8_000_000:
        raise HTTPException(status_code=413, detail="Task backup exceeds the 8 MB import limit")
    try:
        result = restore_owned_tasks(user_id, body.tasks)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **result, "execution": "restored tasks are not automatically re-run"}

@router.get("/tasks/{task_id}/events")
async def events(task_id:str, authorization: str | None = Header(None)):
    user_id = require_user(authorization)
    task = load_task(task_id)
    require_task_owner(task, user_id)
    async def stream():
        sent=0; idle=0
        while idle<30:
            task=load_task(task_id)
            if not task: yield 'event: error\ndata: {"error":"Task not found"}\n\n'; return
            journal=task.get("journal",[])
            while sent<len(journal):
                yield f"id: {sent}\nevent: journal\ndata: {json.dumps(journal[sent],ensure_ascii=False)}\n\n"; sent+=1; idle=0
            if task.get("status") in {"COMPLETED","FAILED","STOPPED","NEEDS_PERMISSION","RECOVERABLE"}:
                yield f"event: state\ndata: {json.dumps({'status':task.get('status')},ensure_ascii=False)}\n\n"; return
            yield ": keepalive\n\n"; idle+=1; await asyncio.sleep(1)
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

@router.post("/tasks/{task_id}/approval")
async def request_approval(task_id:str,body:ApprovalRequest, authorization: str | None = Header(None)):
    user_id = require_user(authorization)
    task = load_task(task_id)
    require_task_owner(task, user_id)
    approval=await create_approval(
        task_id, body.action, body.reason,
        requester_id=user_id, assigned_approver_id=body.approver_id,
    )
    return {"ok":True,"approval":approval}

@router.get("/tasks/{task_id}/approval/{approval_id}")
async def get_assigned_approval(
    task_id: str, approval_id: str, authorization: str | None = Header(None)
):
    """Allow only the assigned approver to retrieve the immutable review details."""
    user_id = require_user(authorization)
    approval = approval_for_assigned_approver(task_id, approval_id, user_id)
    return {"ok": True, "approval": approval}


@router.post("/tasks/{task_id}/approval/{approval_id}/grant")
async def grant_approval(task_id:str,approval_id:str, authorization: str | None = Header(None)):
    # The designated second-party approver is authorized by the approval record,
    # not by task ownership. The service fails closed for legacy/unassigned records.
    user_id = require_user(authorization)
    token=await grant_token(task_id,approval_id, approver_id=user_id)
    return {"ok":True,"approval_id":approval_id,"status":"GRANTED","token":token}

@router.post("/tasks/{task_id}/approval/{approval_id}/revoke")
async def revoke_approval(task_id:str,approval_id:str, authorization: str | None = Header(None)):
    user_id = require_user(authorization)
    task = load_task(task_id)
    require_task_owner(task, user_id)
    await revoke_token(task_id,approval_id)
    return {"ok":True,"approval_id":approval_id,"status":"REVOKED"}

@router.get("/tasks/{task_id}/approvals")
async def approvals(task_id:str, authorization: str | None = Header(None)):
    user_id = require_user(authorization)
    task = load_task(task_id)
    require_task_owner(task, user_id)
    return {"ok":True,"approvals":public_approvals(task_id)}

@router.post("/tasks/{task_id}/approval/consume")
async def consume_approval_route(task_id:str,body:ApprovalUse, authorization: str | None = Header(None)):
    user_id = require_user(authorization)
    task = load_task(task_id)
    require_task_owner(task, user_id)
    approval=await consume_approval(task_id,body.token,"*")
    return {"ok":True,"approval_id":approval["id"],"action":approval["action"]}
