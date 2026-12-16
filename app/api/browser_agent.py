"""AKSI Infinity browser computer-use runtime.

Provides an explicit, permission-gated browser session for navigation and UI actions.
UI-mutating actions require a task-scoped, one-time approval token.
"""
from __future__ import annotations
import asyncio, hashlib, ipaddress, json, secrets, socket
from typing import Any, Dict
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
try:
    from playwright.async_api import Page, async_playwright
except ImportError:
    Page=Any; async_playwright=None
from app.task_store import get as load_task
from app.approval import consume_approval, request_approval as create_approval
from app.api.route_auth import require_user, require_task_owner
router=APIRouter(prefix="/api/agent/browser",tags=["AKSI Browser"])
_SESSIONS:Dict[str,Dict[str,Any]]={}; _LOCK=asyncio.Lock()
class BrowserCreate(BaseModel):
    browser_actions:bool=False; headless:bool=True; task_id:str=Field(min_length=1,max_length=200)
class NavigateRequest(BaseModel): url:str=Field(min_length=8,max_length=4096)
class ClickRequest(BaseModel):
    selector: str = Field(min_length=1, max_length=1000)
    approval_token: str = Field(min_length=16, max_length=200)


class TypeRequest(BaseModel):
    selector: str = Field(min_length=1, max_length=1000)
    text: str = Field(max_length=10000)
    submit: bool = False
    approval_token: str = Field(min_length=16, max_length=200)


class BrowserApprovalRequest(BaseModel):
    action: str = Field(min_length=1, max_length=32)
    selector: str = Field(min_length=1, max_length=1000)
    approver_id: str = Field(min_length=1, max_length=128)
    text: str | None = Field(default=None, max_length=10000)
    submit: bool = False
def _safe_public_url(url:str)->str:
    parsed=urlparse(url)
    if parsed.scheme not in {"http","https"} or not parsed.hostname or parsed.username or parsed.password: raise HTTPException(400,"Only public http(s) URLs without embedded credentials are allowed")
    host=parsed.hostname.lower().rstrip(".")
    if host in {"localhost","localhost.localdomain"} or host.endswith(".local"): raise HTTPException(403,"Local/internal hosts are blocked")
    try:
        addresses=socket.getaddrinfo(host,parsed.port or (443 if parsed.scheme=="https" else 80),type=socket.SOCK_STREAM)
        for item in addresses:
            if not ipaddress.ip_address(item[4][0]).is_global: raise HTTPException(403,"Private, loopback and link-local addresses are blocked")
    except socket.gaierror as exc: raise HTTPException(400,f"Unable to resolve host: {exc}") from exc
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
    if not session or session.get("closed") or session.get("owner_id") != user_id:
        raise HTTPException(404,"Browser session not found")
    task=load_task(session["task_id"])
    if not task:
        raise HTTPException(404,"Task not found")
    require_task_owner(task,user_id)
    return session


def _assert_session_active(session_id: str, session: Dict[str, Any]) -> None:
    """Reject requests that queued behind session closure using a stale reference."""
    if session.get("closed") or _SESSIONS.get(session_id) is not session:
        raise HTTPException(410, "Browser session is closed")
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
        pw=await async_playwright().start(); browser=await pw.chromium.launch(headless=body.headless); context=await browser.new_context(service_workers="block"); page=await context.new_page()
        await context.route("**/*", _guard_browser_request)
        sid=secrets.token_urlsafe(32)
        _SESSIONS[sid]={"pw":pw,"browser":browser,"context":context,"page":page,"task_id":body.task_id,"owner_id":user_id,"action_lock":asyncio.Lock()}
    return {"ok":True,"session_id":sid,"status":"READY","capabilities":["navigate","click","type","read","screenshot"],"task_id":body.task_id}
_TARGET_INTENT_EXPRESSION = r"""(el) => {
    const normalize = (value) => String(value || "").normalize("NFC").replace(/\s+/g, " ").trim();
    const visible = (node) => {
        const rect = node.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return false;
        for (let current = node; current; current = current.parentElement) {
            const style = getComputedStyle(current);
            if (style.display === "none" || style.visibility === "hidden" ||
                Number(style.opacity) === 0 || style.pointerEvents === "none" ||
                current.getAttribute("aria-hidden") === "true") return false;
        }
        const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
        return !!hit && (hit === node || node.contains(hit));
    };
    const ancestors = [];
    let child = el;
    for (let parent = el.parentElement, depth = 0; parent && depth < 3; parent = parent.parentElement, depth++) {
        ancestors.push({
            tag: parent.tagName.toLowerCase(),
            id: parent.id || "",
            role: parent.getAttribute("role") || "",
            aria_label: parent.getAttribute("aria-label") || "",
            action: parent.getAttribute("action") || "",
            method: parent.getAttribute("method") || "",
            text: normalize(parent.innerText).slice(0, 500),
            child_index: Array.prototype.indexOf.call(parent.children, child)
        });
        child = parent;
    }
    const tag = el.tagName.toLowerCase();
    const inputType = (el.getAttribute("type") || "").toLowerCase();
    const value = inputType === "password" ? "[redacted]" :
        (("value" in el && ["input", "textarea", "select", "button"].includes(tag)) ? String(el.value || "").slice(0, 1000) : "");
    return {
        tag,
        id: el.id || "",
        role: el.getAttribute("role") || "",
        type: inputType,
        name: el.getAttribute("name") || "",
        aria_label: el.getAttribute("aria-label") || "",
        aria_disabled: el.getAttribute("aria-disabled") || "",
        aria_controls: el.getAttribute("aria-controls") || "",
        aria_expanded: el.getAttribute("aria-expanded") || "",
        aria_pressed: el.getAttribute("aria-pressed") || "",
        title: el.getAttribute("title") || "",
        placeholder: el.getAttribute("placeholder") || "",
        href: ("href" in el) ? String(el.href || "") : "",
        form_action: el.form ? String(el.form.action || "") : "",
        form_method: el.form ? String(el.form.method || "") : "",
        form_target: el.form ? String(el.form.target || "") : "",
        disabled: !!el.disabled,
        checked: ("checked" in el) ? !!el.checked : null,
        selected: ("selected" in el) ? !!el.selected : null,
        visible_text: normalize(el.innerText).slice(0, 2000),
        value,
        visible: visible(el),
        ancestors
    };
}""";

def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _target_intent_digest(snapshot: Dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(snapshot).encode("utf-8")).hexdigest()


async def _target_intent_snapshot(page: Page, selector: str) -> Dict[str, Any]:
    try:
        snapshot = await page.locator(selector).first.evaluate(_TARGET_INTENT_EXPRESSION)
    except Exception as exc:
        raise HTTPException(409, "Approved target is missing or cannot be inspected") from exc
    if (
        not isinstance(snapshot, dict)
        or not snapshot.get("visible")
        or snapshot.get("disabled")
        or snapshot.get("aria_disabled") == "true"
    ):
        raise HTTPException(409, "Approved target is not visible and enabled")
    return snapshot


async def _action_binding(session_id: str, session: Dict[str, Any], action: str,
                          selector: str, text: str | None = None,
                          submit: bool = False) -> Dict[str, Any]:
    """Bind consent to URL, payload, visible target text and surrounding DOM context."""
    snapshot = await _target_intent_snapshot(session["page"], selector)
    return {
        "version": 2,
        "task_id": session["task_id"],
        "session_id": session_id,
        "page_url": session["page"].url,
        "action": action,
        "selector": selector,
        "text": text if action == "browser.type" else None,
        "submit": bool(submit) if action == "browser.type" else False,
        "target_intent": snapshot,
        "target_intent_digest": _target_intent_digest(snapshot),
    }


async def _click_if_target_intent_unchanged(page: Page, selector: str,
                                            expected: Dict[str, Any]) -> None:
    """Compare the exact DOM snapshot and dispatch click in one synchronous page task."""
    expression = r"""(el, expected) => {
        const normalize = (value) => String(value || "").normalize("NFC").replace(/\s+/g, " ").trim();
        const visible = (node) => {
            const rect = node.getBoundingClientRect();
            if (rect.width <= 0 || rect.height <= 0) return false;
            for (let current = node; current; current = current.parentElement) {
                const style = getComputedStyle(current);
                if (style.display === "none" || style.visibility === "hidden" ||
                    Number(style.opacity) === 0 || style.pointerEvents === "none" ||
                    current.getAttribute("aria-hidden") === "true") return false;
            }
            const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
            return !!hit && (hit === node || node.contains(hit));
        };
        const ancestors = [];
        let child = el;
        for (let parent = el.parentElement, depth = 0; parent && depth < 3; parent = parent.parentElement, depth++) {
            ancestors.push({
                tag: parent.tagName.toLowerCase(), id: parent.id || "",
                role: parent.getAttribute("role") || "",
                aria_label: parent.getAttribute("aria-label") || "",
                action: parent.getAttribute("action") || "",
                method: parent.getAttribute("method") || "",
                text: normalize(parent.innerText).slice(0, 500),
                child_index: Array.prototype.indexOf.call(parent.children, child)
            });
            child = parent;
        }
        const tag = el.tagName.toLowerCase();
        const inputType = (el.getAttribute("type") || "").toLowerCase();
        const value = inputType === "password" ? "[redacted]" :
            (("value" in el && ["input", "textarea", "select", "button"].includes(tag)) ? String(el.value || "").slice(0, 1000) : "");
        const actual = {
            tag, id: el.id || "", role: el.getAttribute("role") || "",
            type: inputType, name: el.getAttribute("name") || "",
            aria_label: el.getAttribute("aria-label") || "",
            aria_disabled: el.getAttribute("aria-disabled") || "",
            aria_controls: el.getAttribute("aria-controls") || "",
            aria_expanded: el.getAttribute("aria-expanded") || "",
            aria_pressed: el.getAttribute("aria-pressed") || "",
            title: el.getAttribute("title") || "",
            placeholder: el.getAttribute("placeholder") || "",
            href: ("href" in el) ? String(el.href || "") : "",
            form_action: el.form ? String(el.form.action || "") : "",
            form_method: el.form ? String(el.form.method || "") : "",
            form_target: el.form ? String(el.form.target || "") : "",
            disabled: !!el.disabled,
            checked: ("checked" in el) ? !!el.checked : null,
            selected: ("selected" in el) ? !!el.selected : null,
            visible_text: normalize(el.innerText).slice(0, 2000),
            value, visible: visible(el), ancestors
        };
        const stable = (value) => Array.isArray(value) ? "[" + value.map(stable).join(",") + "]" :
            (value && typeof value === "object" ? "{" + Object.keys(value).sort().map(k => JSON.stringify(k) + ":" + stable(value[k])).join(",") + "}" : JSON.stringify(value));
        if (stable(actual) !== stable(expected)) throw new Error("Visible target or its context changed after approval");
        el.click();
        return true;
    }"""
    try:
        await page.locator(selector).first.evaluate(expression, expected)
    except Exception as exc:
        raise HTTPException(409, "Visible target or its context changed after approval; request a new approval") from exc


@router.post("/sessions/{session_id}/approval")
async def request_browser_approval(
    session_id: str,
    body: BrowserApprovalRequest,
    user_id: str = Depends(require_user),
):
    session = await _session(session_id, user_id)
    if body.action not in {"browser.click", "browser.type"}:
        raise HTTPException(400, "Unsupported browser action")
    if body.action == "browser.click" and (body.text is not None or body.submit):
        raise HTTPException(400, "Click approval cannot include typing parameters")
    if body.action == "browser.type" and body.text is None:
        raise HTTPException(400, "Typing approval requires exact text")
    async with session["action_lock"]:
        _assert_session_active(session_id, session)
        binding = await _action_binding(
            session_id, session, body.action, body.selector, body.text, body.submit
        )
        approval = await create_approval(
            session["task_id"],
            body.action,
            "Browser action with exact target and payload",
            requester_id=user_id,
            assigned_approver_id=body.approver_id,
            binding=binding,
        )
    return {"ok": True, "approval": approval, "binding": binding}


@router.post("/sessions/{session_id}/navigate")
async def navigate(session_id:str,body:NavigateRequest,user_id:str=Depends(require_user)):
    session = await _session(session_id, user_id)
    async with session["action_lock"]:
        _assert_session_active(session_id, session)
        page: Page = session["page"]
        await page.goto(_safe_public_url(body.url), wait_until="domcontentloaded", timeout=30000)
        return {"ok": True, "url": page.url, "title": await page.title()}
@router.post("/sessions/{session_id}/click")
async def click(session_id:str,body:ClickRequest,user_id:str=Depends(require_user)):
    session = await _session(session_id, user_id)
    async with session["action_lock"]:
        _assert_session_active(session_id, session)
        binding = await _action_binding(session_id, session, "browser.click", body.selector)
        await consume_approval(
            session["task_id"], body.approval_token, "browser.click", binding=binding
        )
        page: Page = session["page"]
        await _click_if_target_intent_unchanged(page, body.selector, binding["target_intent"])
        return {"ok": True, "url": page.url, "title": await page.title()}
@router.post("/sessions/{session_id}/type")
async def type_text(session_id:str,body:TypeRequest,user_id:str=Depends(require_user)):
    session = await _session(session_id, user_id)
    async with session["action_lock"]:
        _assert_session_active(session_id, session)
        binding = await _action_binding(
            session_id, session, "browser.type", body.selector, body.text, body.submit
        )
        await consume_approval(
            session["task_id"], body.approval_token, "browser.type", binding=binding
        )
        page: Page = session["page"]
        await page.locator(body.selector).first.fill(body.text, timeout=15000)
        if body.submit:
            await page.locator(body.selector).first.press("Enter")
        return {"ok": True, "url": page.url, "title": await page.title()}
@router.get("/sessions/{session_id}/read")
async def read_page(session_id:str,user_id:str=Depends(require_user)):
    session = await _session(session_id, user_id)
    async with session["action_lock"]:
        _assert_session_active(session_id, session)
        page: Page = session["page"]
        text = await page.locator("body").inner_text(timeout=15000)
        return {"ok": True, "url": page.url, "title": await page.title(), "text": text[:30000]}


@router.get("/sessions/{session_id}/screenshot")
async def screenshot(session_id:str,user_id:str=Depends(require_user)):
    session = await _session(session_id, user_id)
    async with session["action_lock"]:
        _assert_session_active(session_id, session)
        page: Page = session["page"]
        data = await page.screenshot(type="png")
        import base64
        return {"ok": True, "url": page.url, "png_base64": base64.b64encode(data).decode("ascii")}


@router.delete("/sessions/{session_id}")
async def close_browser_session(session_id:str,user_id:str=Depends(require_user)):
    session = await _session(session_id, user_id)
    async with session["action_lock"]:
        _assert_session_active(session_id, session)
        session["closed"] = True
        try:
            await session["context"].close()
            await session["browser"].close()
            await session["pw"].stop()
        finally:
            _SESSIONS.pop(session_id, None)
    return {"ok": True, "status": "CLOSED"}
