"""A2A v1.0 JSON-RPC endpoint for the public AKSI agent.

The endpoint is intentionally synchronous and side-effect-free: it can answer
messages, but it cannot execute arbitrary tools or mutate user accounts.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from collections import deque
from typing import Any, Dict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from app.core.agents import run_swarm
from app.core.cognitive_runtime import safe_math

router = APIRouter(tags=["A2A"])
_RATE_WINDOW_SECONDS = 60.0
_RATE_LIMIT = 20
_MAX_BODY_BYTES = 16_384
_MAX_TEXT_CHARS = 4_000
_requests: dict[str, deque[float]] = {}
_last_prune = 0.0


def _agent_base_url() -> str:
    return os.getenv("AKSI_A2A_PUBLIC_URL", "https://aksi-backend-ym4b.onrender.com").rstrip("/")


def _agent_card() -> Dict[str, Any]:
    base = _agent_base_url()
    return {
        "name": "AKSI",
        "description": (
            "An independent, evidence-aware agent from the AKSI project. "
            "It uses a local no-paid-model specialist runtime and bounded arithmetic. "
            "Its research skill may query public Wikipedia endpoints. It does not execute external actions."
        ),
        "supportedInterfaces": [{
            "url": f"{base}/a2a",
            "protocolBinding": "JSONRPC",
            "protocolVersion": "1.0",
        }],
        "version": "1.0.0",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
        },
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {
                "id": "evidence-aware-reasoning",
                "name": "Evidence-aware reasoning",
                "description": "Processes a question through AKSI's local specialist swarm and labels runtime limitations.",
                "tags": ["reasoning", "evidence", "analysis", "local"],
                "examples": ["Analyze the trade-offs of two approaches."],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain"],
            },
            {
                "id": "bounded-arithmetic",
                "name": "Bounded arithmetic",
                "description": "Evaluates a restricted arithmetic grammar without Python eval or unbounded expressions.",
                "tags": ["math", "calculation", "verification"],
                "examples": ["(125 * 8) / 5"],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain"],
            },
            {
                "id": "research-summary",
                "name": "Research summary",
                "description": "Uses the built-in specialist research agent, which may query public Wikipedia endpoints.",
                "tags": ["research", "sources", "summary"],
                "examples": ["Find a concise sourced overview of the Turing machine."],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain"],
            },
        ],
    }


def _error(
    request_id: Any,
    code: int,
    message: str,
    status_code: int = 200,
    data: Dict[str, Any] | None = None,
) -> JSONResponse:
    error: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return JSONResponse(
        status_code=status_code,
        content={"jsonrpc": "2.0", "id": request_id, "error": error},
    )


async def _read_limited_body(request: Request) -> bytes | None:
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > _MAX_BODY_BYTES:
                return None
            body.extend(chunk)
    except ClientDisconnect:
        return b""
    return bytes(body)


def _supports_a2a_version(version: str) -> bool:
    parts = version.split(".")
    return (
        len(parts) in (2, 3)
        and all(part.isdigit() for part in parts)
        and parts[0] == "1"
        and parts[1] == "0"
    )


def _allow_request(client_key: str) -> bool:
    global _last_prune
    now = time.monotonic()
    if now - _last_prune >= _RATE_WINDOW_SECONDS:
        stale = [key for key, values in _requests.items() if not values or now - values[-1] >= _RATE_WINDOW_SECONDS]
        for key in stale:
            _requests.pop(key, None)
        _last_prune = now
    if client_key not in _requests and len(_requests) >= 4096:
        oldest = min(_requests, key=lambda key: _requests[key][-1] if _requests[key] else 0.0)
        _requests.pop(oldest, None)
    bucket = _requests.setdefault(client_key, deque())
    while bucket and now - bucket[0] >= _RATE_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= _RATE_LIMIT:
        return False
    bucket.append(now)
    return True


@router.get("/.well-known/agent-card.json")
async def public_agent_card():
    """Return the A2A v1.0 discovery card. No credentials are exposed."""
    return _agent_card()


@router.get("/api/a2a/status")
async def a2a_status():
    return {
        "ok": True,
        "agent": "AKSI",
        "protocol": "A2A",
        "protocol_version": "1.0",
        "transport": "JSON-RPC over HTTPS",
        "endpoint": f"{_agent_base_url()}/a2a",
        "execution": "message-only; no external actions",
        "paid_models": False,
    }


@router.post("/a2a")
async def a2a_rpc(request: Request):
    """Implement the A2A 1.0 SendMessage JSON-RPC method."""
    content_length = request.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > _MAX_BODY_BYTES:
        return _error(None, -32600, "Request body exceeds 16 KiB.", 413)
    raw_body = await _read_limited_body(request)
    if raw_body is None:
        return _error(None, -32600, "Request body exceeds 16 KiB.", 413)
    if not raw_body:
        return _error(None, -32700, "Empty or disconnected request body.")
    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error(None, -32700, "Parse error.")
    if not isinstance(payload, dict):
        return _error(None, -32600, "JSON-RPC request must be an object.")
    request_id = payload.get("id")
    if payload.get("jsonrpc") != "2.0" or "id" not in payload or not isinstance(payload.get("method"), str):
        return _error(request_id, -32600, "Invalid JSON-RPC 2.0 request.")
    if "a2a-version" in request.headers:
        requested_version = request.headers.get("a2a-version", "")
    else:
        requested_version = request.query_params.get("A2A-Version", "")
    effective_version = requested_version or "0.3"
    if not _supports_a2a_version(requested_version):
        return _error(
            request_id,
            -32009,
            f"A2A protocol version {effective_version} is not supported; supported version is 1.0.",
            400,
            {"requestedVersion": effective_version, "supportedVersions": ["1.0"]},
        )
    if payload["method"] != "SendMessage":
        return _error(request_id, -32601, "Method not found. Supported method: SendMessage.")
    client_key = request.client.host if request.client else "unknown"
    if not _allow_request(client_key):
        return _error(request_id, -32010, "Rate limit exceeded; retry after one minute.", 429)

    params = payload.get("params")
    message = params.get("message") if isinstance(params, dict) else None
    if not isinstance(message, dict):
        return _error(request_id, -32602, "params.message is required.")
    if message.get("role") != "ROLE_USER":
        return _error(request_id, -32602, "Incoming message role must be ROLE_USER.")
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        return _error(request_id, -32602, "message.parts must contain at least one text part.")

    text_parts = []
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("text"), str) or any(key in part for key in ("raw", "url", "data")):
            return _error(request_id, -32602, "AKSI currently accepts text parts only.")
        text_parts.append(part["text"])
    user_text = "\n".join(text_parts).strip()
    if not user_text:
        return _error(request_id, -32602, "Message text cannot be empty.")
    if len(user_text) > _MAX_TEXT_CHARS:
        return _error(request_id, -32602, "Message text exceeds 4000 characters.")

    try:
        arithmetic = safe_math(user_text)
        if arithmetic is not None:
            answer = f"Результат: {arithmetic}"
            metadata = {
                "engine": "AKSI bounded arithmetic",
                "epistemic": "calculated",
                "paid_models": False,
                "side_effects": False,
            }
        else:
            result = await run_swarm(user_text)
            answer = str(result.get("summary") or "AKSI не смогла сформировать ответ.")
            metadata = {
                "engine": "AKSI specialist swarm (no paid models)",
                "epistemic": "multi-agent synthesis; not a formal proof",
                "agents": result.get("agents_run", []),
                "digest": result.get("digest"),
                "digest_alg": result.get("digest_alg"),
                "paid_models": False,
                "side_effects": False,
                "ok": bool(result.get("ok", False)),
            }
    except Exception:
        return _error(request_id, -32603, "AKSI runtime failed; no external action was performed.", 500)

    reply = {
        "messageId": str(uuid.uuid4()),
        "contextId": str(message.get("contextId") or uuid.uuid4()),
        "role": "ROLE_AGENT",
        "parts": [{"text": answer, "mediaType": "text/plain"}],
        "metadata": metadata,
    }
    return {"jsonrpc": "2.0", "id": request_id, "result": {"message": reply}}
