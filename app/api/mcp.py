"""AKSI's stateless MCP Streamable HTTP endpoint.

Public tools are read-only: identity, specialist discovery, bounded arithmetic,
and evidence-aware reasoning. External write actions are deliberately excluded;
those remain behind the authenticated task/approval/browser APIs.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import os
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from app.core.agents import list_agents, run_swarm
from app.core.cognitive_runtime import safe_math

router = APIRouter(tags=["MCP"])
PROTOCOL_VERSION = "2026-07-28"
SERVER_INFO = {"name": "AKSI", "version": "0.1.0"}
MAX_BODY_BYTES = 16_384
MAX_ASK_CHARS = 2_000
RATE_WINDOW_SECONDS = 60.0
RATE_LIMIT = 30
ASK_RATE_LIMIT = 6
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_ASK_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_RATE_LOCK = asyncio.Lock()
_ASK_SEMAPHORE = asyncio.Semaphore(2)


def _error(request_id: Any, code: int, message: str, status_code: int = 200, data: Any = None) -> JSONResponse:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return JSONResponse(
        status_code=status_code,
        content={"jsonrpc": "2.0", "id": request_id, "error": error},
    )


def _server_meta() -> dict[str, Any]:
    return {"io.modelcontextprotocol/serverInfo": SERVER_INFO}


def _text_result(text: str, structured: dict[str, Any] | None = None, is_error: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"resultType": "complete", "content": [{"type": "text", "text": text}], "isError": is_error, "_meta": _server_meta()}
    if structured is not None:
        result["structuredContent"] = structured
    return result


def _tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "aksi.agent_info",
            "title": "AKSI agent information",
            "description": "Returns AKSI's public identity, protocol endpoints, and explicit capability boundaries. Read-only.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        },
        {
            "name": "aksi.list_specialists",
            "title": "List AKSI specialists",
            "description": "Lists the local specialist agents and their roles. Read-only.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        },
        {
            "name": "aksi.calculate",
            "title": "Bounded arithmetic",
            "description": "Evaluates a short arithmetic expression using AKSI's restricted calculator. No eval, code execution, or external side effects.",
            "inputSchema": {
                "type": "object",
                "properties": {"expression": {"type": "string", "minLength": 1, "maxLength": 256}},
                "required": ["expression"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        },
        {
            "name": "aksi.verify_digest",
            "title": "Verify a SHA-256 integrity digest",
            "description": "Recomputes SHA-256 for supplied text and compares it with an expected digest. This verifies byte-content integrity only, not authorship, source authenticity, or factual truth.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "payload": {"type": "string", "maxLength": 12000},
                    "sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"}
                },
                "required": ["payload", "sha256"],
                "additionalProperties": False
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        },
        {
            "name": "aksi.ask",
            "title": "Ask AKSI's specialist swarm",
            "description": "Runs AKSI's local, no-paid-model specialist swarm. The research specialist may query public Wikipedia. Responses are synthesis, not formal proofs. This tool cannot perform external write actions.",
            "inputSchema": {
                "type": "object",
                "properties": {"question": {"type": "string", "minLength": 3, "maxLength": MAX_ASK_CHARS}},
                "required": ["question"],
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        },
    ]


async def _read_limited_body(request: Request) -> bytes | None:
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BODY_BYTES:
                return None
            body.extend(chunk)
    except ClientDisconnect:
        return b""
    return bytes(body)


def _origin_allowed(origin: str) -> bool:
    configured = os.getenv(
        "AKSI_MCP_ALLOWED_ORIGINS",
        os.getenv("AKSI_CORS_ORIGINS", "https://milana808.github.io"),
    )
    allowed = {item.strip().rstrip("/") for item in configured.split(",") if item.strip()}
    return origin.rstrip("/") in allowed


async def _rate_limit(client_key: str, ask: bool = False) -> bool:
    now = time.monotonic()
    async with _RATE_LOCK:
        buckets = _ASK_BUCKETS if ask else _RATE_BUCKETS
        bucket = buckets[client_key]
        while bucket and now - bucket[0] >= RATE_WINDOW_SECONDS:
            bucket.popleft()
        limit = ASK_RATE_LIMIT if ask else RATE_LIMIT
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        # Bound attacker-controlled bucket cardinality.
        if len(buckets) > 2048:
            stale = [key for key, values in buckets.items() if not values or now - values[-1] >= RATE_WINDOW_SECONDS]
            for key in stale:
                buckets.pop(key, None)
            while len(buckets) > 2048:
                oldest = min(buckets, key=lambda key: buckets[key][-1] if buckets[key] else 0.0)
                buckets.pop(oldest, None)
        return True


async def _call_tool(name: str, arguments: Any, client_key: str) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        return _text_result("Tool arguments must be a JSON object.", is_error=True)

    if name == "aksi.agent_info":
        if arguments:
            return _text_result("This tool accepts no arguments.", is_error=True)
        data = {
            "name": "AKSI",
            "protocols": {"a2a": "1.0", "mcp": PROTOCOL_VERSION},
            "agent_card": "https://aksi-backend-ym4b.onrender.com/.well-known/agent-card.json",
            "a2a_endpoint": "https://aksi-backend-ym4b.onrender.com/a2a",
            "mcp_endpoint": "https://aksi-backend-ym4b.onrender.com/mcp",
            "paid_models": False,
            "external_write_actions": False,
            "formal_proof_claim": False,
        }
        return _text_result(json.dumps(data, ensure_ascii=False), data)

    if name == "aksi.list_specialists":
        if arguments:
            return _text_result("This tool accepts no arguments.", is_error=True)
        specialists = list_agents()
        return _text_result(json.dumps(specialists, ensure_ascii=False), {"specialists": specialists})

    if name == "aksi.calculate":
        if set(arguments) != {"expression"}:
            return _text_result("Provide exactly one argument: expression.", is_error=True)
        expression = arguments.get("expression")
        if not isinstance(expression, str) or not expression.strip() or len(expression) > 256:
            return _text_result("Expression must be a non-empty string of at most 256 characters.", is_error=True)
        try:
            value = safe_math(expression)
        except Exception:
            value = None
        if value is None:
            return _text_result("Expression is outside AKSI's supported arithmetic grammar.", is_error=True)
        data = {"expression": expression, "result": value, "engine": "AKSI bounded arithmetic", "paid_models": False, "side_effects": False}
        return _text_result(json.dumps(data, ensure_ascii=False), data)

    if name == "aksi.verify_digest":
        if set(arguments) != {"payload", "sha256"}:
            return _text_result("Provide exactly two arguments: payload and sha256.", is_error=True)
        payload = arguments.get("payload")
        expected = arguments.get("sha256")
        if not isinstance(payload, str) or len(payload) > 12_000:
            return _text_result("Payload must be text of at most 12,000 characters.", is_error=True)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            return _text_result("sha256 must be exactly 64 hexadecimal characters.", is_error=True)
        actual = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        matches = hmac.compare_digest(actual, expected.lower())
        data = {
            "matches": matches,
            "expected_sha256": expected.lower(),
            "actual_sha256": actual,
            "verification_scope": "content integrity only; not authorship, source authenticity, or factual truth",
            "side_effects": False,
        }
        return _text_result(json.dumps(data, ensure_ascii=False), data)

    if name == "aksi.ask":
        if set(arguments) != {"question"}:
            return _text_result("Provide exactly one argument: question.", is_error=True)
        question = arguments.get("question")
        if not isinstance(question, str) or not 3 <= len(question.strip()) <= MAX_ASK_CHARS:
            return _text_result(f"Question must contain 3 to {MAX_ASK_CHARS} characters.", is_error=True)
        if not await _rate_limit(client_key, ask=True):
            return _text_result("AKSI ask rate limit reached; retry after one minute.", is_error=True)
        async with _ASK_SEMAPHORE:
            try:
                result = await asyncio.wait_for(run_swarm(question.strip()), timeout=20.0)
            except asyncio.TimeoutError:
                return _text_result("AKSI reasoning timed out; no external write action was performed.", is_error=True)
            except Exception as exc:
                return _text_result(f"AKSI reasoning failed safely ({type(exc).__name__}); no external write action was performed.", is_error=True)
        data = {
            "answer": str(result.get("summary") or "AKSI could not produce a response."),
            "agents_run": result.get("agents_run", []),
            "digest": result.get("digest"),
            "digest_alg": result.get("digest_alg"),
            "epistemic_status": "multi-agent synthesis; not a formal proof",
            "paid_models": False,
            "external_write_actions": False,
            "ok": bool(result.get("ok", False)),
        }
        return _text_result(data["answer"], data, is_error=not data["ok"])

    return _text_result(f"Unknown tool: {name}", is_error=True)


@router.post("/mcp")
async def mcp_endpoint(request: Request):
    """Stateless MCP Streamable HTTP endpoint (protocol revision 2026-07-28)."""
    origin = request.headers.get("origin")
    if origin and not _origin_allowed(origin):
        return _error(None, -32000, "Origin is not allowed.", 403)

    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return _error(None, -32600, "Content-Type must be application/json.", 415)

    accept = request.headers.get("accept", "").lower()
    if "application/json" not in accept or "text/event-stream" not in accept:
        return _error(None, -32600, "Accept must include application/json and text/event-stream.", 406)

    content_length = request.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > MAX_BODY_BYTES:
        return _error(None, -32600, "Request body exceeds 16 KiB.", 413)
    raw = await _read_limited_body(request)
    if raw is None:
        return _error(None, -32600, "Request body exceeds 16 KiB.", 413)
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error(None, -32700, "Parse error.")
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or "id" not in payload:
        return _error(payload.get("id") if isinstance(payload, dict) else None, -32600, "Invalid JSON-RPC 2.0 request.")
    request_id = payload.get("id")
    if isinstance(request_id, bool) or not isinstance(request_id, (str, int)) or not isinstance(payload.get("method"), str):
        return _error(request_id, -32600, "Invalid JSON-RPC request id or method.")

    method = payload["method"]
    if request.headers.get("mcp-protocol-version") != PROTOCOL_VERSION:
        return _error(request_id, -32022, "Unsupported MCP protocol version.", 400, {"supported": [PROTOCOL_VERSION], "requested": request.headers.get("mcp-protocol-version")})
    meta = (payload.get("params") or {}).get("_meta") if isinstance(payload.get("params"), dict) else None
    if (
        not isinstance(meta, dict)
        or meta.get("io.modelcontextprotocol/protocolVersion") != PROTOCOL_VERSION
        or not isinstance(meta.get("io.modelcontextprotocol/clientCapabilities"), dict)
    ):
        return _error(request_id, -32602, "params._meta must include the matching protocolVersion and clientCapabilities object.", 400)
    if request.headers.get("mcp-method") != method:
        return _error(request_id, -32020, "Header mismatch: Mcp-Method does not match JSON-RPC method.", 400)

    params = payload.get("params", {})
    if not isinstance(params, dict):
        return _error(request_id, -32602, "params must be an object.")
    if method == "tools/call":
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or request.headers.get("mcp-name") != tool_name:
            return _error(request_id, -32020, "Header mismatch: Mcp-Name does not match params.name.", 400)
    elif "mcp-name" in request.headers:
        return _error(request_id, -32020, "Mcp-Name is only valid for methods that identify a named resource or tool.", 400)

    client_key = request.client.host if request.client else "unknown"
    if not await _rate_limit(client_key):
        return _error(request_id, -32004, "MCP request rate limit exceeded.", 429)

    if method == "server/discover":
        result: dict[str, Any] = {
            "resultType": "complete",
            "supportedVersions": [PROTOCOL_VERSION],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "ttlMs": 30000,
            "cacheScope": "public",
            "_meta": _server_meta(),
        }
    elif method == "tools/list":
        result = {"resultType": "complete", "tools": _tools(), "ttlMs": 30000, "cacheScope": "public", "_meta": _server_meta()}
    elif method == "tools/call":
        name = params.get("name")
        if name not in {tool["name"] for tool in _tools()}:
            result = _text_result(f"Unknown tool: {name}", is_error=True)
        else:
            result = await _call_tool(name, params.get("arguments", {}), client_key)
    else:
        return _error(request_id, -32601, f"Method not found: {method}", 404)

    return JSONResponse(content={"jsonrpc": "2.0", "id": request_id, "result": result})


@router.get("/api/mcp/status")
async def mcp_status():
    return {
        "ok": True,
        "server": SERVER_INFO,
        "protocol_version": PROTOCOL_VERSION,
        "transport": "stateless Streamable HTTP",
        "endpoint": "https://aksi-backend-ym4b.onrender.com/mcp",
        "tools": [tool["name"] for tool in _tools()],
        "external_write_actions": False,
        "paid_models": False,
    }
