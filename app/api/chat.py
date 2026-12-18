"""SSE / plain chat with АКСИ — LLM + transparent offline fallback."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

router = APIRouter(tags=["chat"])


class HistoryBackupExportRequest(BaseModel):
    session_id: str = Field(min_length=32, max_length=128)

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{32,128}", value):
            raise ValueError("session_id must be a high-entropy identifier")
        return value


class HistoryBackupRestoreRequest(BaseModel):
    format: str = Field(max_length=40)
    version: int
    session_id: str = Field(min_length=32, max_length=128)
    messages: List[Dict[str, Any]] = Field(max_length=200)

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{32,128}", value):
            raise ValueError("session_id must be a high-entropy identifier")
        return value


class ChatBody(BaseModel):
    message: Optional[str] = Field(default=None, max_length=12000)
    content: Optional[str] = Field(default=None, max_length=12000)
    mode: str = Field(default="aksi", max_length=40)
    history: List[Dict[str, Any]] = Field(default_factory=list, max_length=30)
    memory: str = Field(default="", max_length=8000)
    session_id: Optional[str] = Field(default=None, min_length=32, max_length=128)

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        if len(value) < 32 or not re.fullmatch(r"[A-Za-z0-9_.:-]{32,128}", value):
            raise ValueError("session_id must be a high-entropy identifier of at least 32 characters; omit it to create a private session")
        return value

    @field_validator("message", "content")
    @classmethod
    def normalize_text(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if value is not None else None


def _message(body: ChatBody) -> str:
    return (body.message or body.content or "").strip()


async def _stream_chunks(message: str, mode: str, history, memory: str, session_id: str):
    # Fall back only when the gateway module cannot be imported. Runtime errors must
    # not silently switch engines after a partial answer has already been sent.
    try:
        from app.core.llm import generate
    except ImportError:
        from app.core.aksi_engine import aksi_stream
        async for chunk in aksi_stream(message, mode, history, memory):
            yield chunk
        return

    async for chunk in generate(message, session_id=session_id, history=history, memory_text=memory):
        yield chunk


def _sse_response(body: ChatBody, session_id: str) -> StreamingResponse:
    message = _message(body)
    async def gen():
        full = []
        async for chunk in _stream_chunks(message, body.mode, body.history, body.memory, session_id):
            full.append(chunk)
            yield f"data: {json.dumps({'content': chunk}, ensure_ascii=False)}\n\n"
        answer = "".join(full)
        try:
            from app.core.crypto import get_crypto
            crypto = get_crypto()
            done = {"done": True, "signature": crypto.sign_message(answer + message)[:48], "did": crypto.get_did(), "session_id": session_id}
        except Exception:
            from app.core.resonance import get_did, sign_short
            done = {"done": True, "signature": sign_short(answer), "did": get_did(), "session_id": session_id}
        yield f"data: {json.dumps(done, ensure_ascii=False)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@router.get("/api/chat/status")
async def chat_status():
    """Disclose the configured inference mode without exposing secrets."""
    from app.core.llm import generation_status
    return generation_status()


@router.post("/api/chat/history/backup/export")
async def export_history_backup(body: HistoryBackupExportRequest):
    """Export a conversation addressed by its high-entropy bearer session ID."""
    from app.core import memory
    messages = memory.export_session(body.session_id)
    payload = {
        "format": "AKSI_DIALOGUE_BACKUP",
        "version": 1,
        "session_id": body.session_id,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "messages": messages,
    }
    if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > 8_000_000:
        raise HTTPException(status_code=413, detail="Dialogue backup exceeds the 8 MB export limit")
    return payload


@router.post("/api/chat/history/backup/restore")
async def restore_history_backup(body: HistoryBackupRestoreRequest):
    """Restore a conversation only for the caller holding its session bearer secret."""
    from app.core import memory
    if body.format != "AKSI_DIALOGUE_BACKUP" or body.version != 1:
        raise HTTPException(status_code=400, detail="Unsupported AKSI dialogue backup format")
    if len(json.dumps(body.model_dump(), ensure_ascii=False).encode("utf-8")) > 8_000_000:
        raise HTTPException(status_code=413, detail="Dialogue backup exceeds the 8 MB import limit")
    try:
        restored = memory.restore_session(body.session_id, body.messages)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "session_id": body.session_id, "restored_messages": restored}


@router.post("/api/chat/stream")
@router.post("/api/aksi/chat")
@router.post("/chat/stream")
async def chat_stream(body: ChatBody):
    if not _message(body):
        raise HTTPException(status_code=422, detail="message required")
    session_id = body.session_id or uuid.uuid4().hex
    return _sse_response(body, session_id)


@router.post("/api/chat")
async def chat_once(body: ChatBody):
    message = _message(body)
    if not message:
        raise HTTPException(status_code=422, detail="message required")
    session_id = body.session_id or uuid.uuid4().hex
    chunks = []
    async for chunk in _stream_chunks(message, body.mode, body.history, body.memory, session_id):
        chunks.append(chunk)
    answer = "".join(chunks)
    try:
        from app.core.crypto import get_crypto
        crypto = get_crypto()
        return {"answer": answer, "did": crypto.get_did(), "signature": crypto.sign_message(answer)[:48], "session_id": session_id}
    except Exception:
        from app.core.resonance import get_did, sign_short
        return {"answer": answer, "did": get_did(), "signature": sign_short(answer), "session_id": session_id}
