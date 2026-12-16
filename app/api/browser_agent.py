"""AKSI Infinity browser computer-use runtime.

Provides an explicit, permission-gated browser session for navigation and UI actions.
UI-mutating actions require a task-scoped, one-time approval token.
"""
from __future__ import annotations
import asyncio, secrets
from typing import Any, Dict
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
try:
    from playwright.async_api import Page, async_playwright
except ImportError:
    Page=Any; async_playwright=None
from app.task_store import get as load_task
from app.approval import consume_approval
from app.api.route_auth import require_user, require_task_owner
from app.pinned_egress_proxy import PinnedEgressProxy
router=APIRouter(prefix="/api/agent/browser",tags=["AKSI Browser"])
_SESSIONS:Dict[str,Dict[str,Any]]={}; _LOCK=asyncio.Lock()
class BrowserCreate(BaseModel):
    browser_actions:bool=False; headless:bool=True; task_id:str=Field(min_length=1,max_length=200)
class NavigateRequest(BaseModel): url:str=Field(min_length=8,max_length=4096)
class ClickRequest(BaseModel): selector:str=Field(min_length=1,max_length=1000); approval_token:str=Field(min_length=16,max_length=200)
class TypeRequest(BaseModel): selector:str=Field(min_length=1,max_length=1000); text:str=Field(max_length=10000); submit:bool=False; approval_token:str=Field(min_length=16,max_length=200)
def _safe_public_url(url:str)->str:
    """Validate URL syntax only; destination IP policy is enforced at proxy connect time."""
    parsed=urlparse(url)
    if parsed.scheme not in {"http","https"} or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(400,"Only public http(s) URLs without embedded credentials are allowed")
    host=parsed.hostname.lower().rstrip(".")
    if host in {"localhost","localhost.localdomain"} or host.endswith(".local"):
        raise HTTPException(403,"Local/internal hosts are blocked")
    try:
        if parsed.port is not None and parsed.port not in {80,443}:
            raise HTTPException(403,"Only ports 80 and 443 are allowed")
    except ValueError as exc:
        raise HTTPException(400,"Invalid URL port") from exc
    return url

async def _guard_browser_request(route, request) -> None:
    """Block private/internal destinations for every browser request, not only navigation."""
    try:
        _safe_public_url(request.url)
    except HTTPException:
        await route.abort()
        return
    await route.continue_()

async def _session(session_id:str, user_id:str):
    session=_SESSIONS.get(session_id)
    if not session or session.get("owner_id") != user_id:
        raise HTTPException(404,"Browser session not found")
    task=load_task(session["task_id"])
    if not task:
        raise HTTPException(404,"Task not found")
    require_task_owner(task,user_id)
    return session
@router.post("/sessions")
async def create_browser_session(body:BrowserCreate, user_id:str=Depends(require_user)):
    if not body.browser_actions: raise HTTPException(403,"browser_actions permission is required")
    task=load_task(body.task_id)
    if not task: raise HTTPException(404,"Task not found")
    require_task_owner(task,user_id)
    if not (task.get("permissions") or {}).get("browser_actions"):
        raise HTTPException(403,"Task does not grant browser_actions permission")
    if async_playwright is None: raise HTTPException(503,"Playwright is not installed")
    async with _LOCK:
        proxy=PinnedEgressProxy().start()
        pw=None
        try:
            pw=await async_playwright().start()
            browser=await pw.chromium.launch(
                headless=body.headless,
                proxy={"server":proxy.url,"bypass":""},
                args=["--no-sandbox","--disable-quic","--dns-prefetch-disable","--force-webrtc-ip-handling-policy=disable_non_proxied_udp","--proxy-bypass-list=<-loopback>"],
            )
            context=await browser.new_context()
            page=await context.new_page()
            await page.route("**/*", _guard_browser_request)
            sid=secrets.token_urlsafe(32)
            _SESSIONS[sid]={"pw":pw,"browser":browser,"context":context,"page":page,"proxy":proxy,"task_id":body.task_id,"owner_id":user_id}
        except Exception:
            proxy.close()
            if pw is not None:
                await pw.stop()
            raise
    return {"ok":True,"session_id":sid,"status":"READY","capabilities":["navigate","click","type","read","screenshot"],"task_id":body.task_id}
@router.post("/sessions/{session_id}/navigate")
async def navigate(session_id:str,body:NavigateRequest,user_id:str=Depends(require_user)):
    session=await _session(session_id,user_id); page:Page=session["page"]; await page.goto(_safe_public_url(body.url),wait_until="domcontentloaded",timeout=30000); return {"ok":True,"url":page.url,"title":await page.title()}
@router.post("/sessions/{session_id}/click")
async def click(session_id:str,body:ClickRequest,user_id:str=Depends(require_user)):
    session=await _session(session_id,user_id); await consume_approval(session["task_id"],body.approval_token,"browser.click"); page:Page=session["page"]; await page.locator(body.selector).first.click(timeout=15000); return {"ok":True,"url":page.url,"title":await page.title()}
@router.post("/sessions/{session_id}/type")
async def type_text(session_id:str,body:TypeRequest,user_id:str=Depends(require_user)):
    session=await _session(session_id,user_id); await consume_approval(session["task_id"],body.approval_token,"browser.type"); page:Page=session["page"]; await page.locator(body.selector).first.fill(body.text,timeout=15000)
    if body.submit: await page.locator(body.selector).first.press("Enter")
    return {"ok":True,"url":page.url,"title":await page.title()}
@router.get("/sessions/{session_id}/read")
async def read_page(session_id:str,user_id:str=Depends(require_user)):
    session=await _session(session_id,user_id); page:Page=session["page"]; text=await page.locator("body").inner_text(timeout=15000); return {"ok":True,"url":page.url,"title":await page.title(),"text":text[:30000]}
@router.get("/sessions/{session_id}/screenshot")
async def screenshot(session_id:str,user_id:str=Depends(require_user)):
    session=await _session(session_id,user_id); page:Page=session["page"]; data=await page.screenshot(type="png"); import base64; return {"ok":True,"url":page.url,"png_base64":base64.b64encode(data).decode("ascii")}
@router.delete("/sessions/{session_id}")
async def close_browser_session(session_id:str,user_id:str=Depends(require_user)):
    session=await _session(session_id,user_id);
    try:
        await session["context"].close(); await session["browser"].close(); await session["pw"].stop()
    finally:
        session["proxy"].close(); _SESSIONS.pop(session_id,None)
    return {"ok":True,"status":"CLOSED"}
