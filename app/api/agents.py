"""API for AKSI multi-agent swarm."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.agents import list_agents, run_agent, run_swarm

router = APIRouter(tags=["agents"])

_RATE_WINDOW_SECONDS = 60.0
_RATE_LIMIT = 20
_MAX_CLIENT_BUCKETS = 4096
_requests: dict[str, deque[float]] = defaultdict(deque)


def _allow_request(client_key: str) -> bool:
    now = time.monotonic()
    bucket = _requests[client_key]
    while bucket and now - bucket[0] >= _RATE_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= _RATE_LIMIT:
        return False
    bucket.append(now)

    # Bound memory used by unauthenticated client identifiers.
    if len(_requests) > _MAX_CLIENT_BUCKETS:
        for key, values in list(_requests.items()):
            while values and now - values[0] >= _RATE_WINDOW_SECONDS:
                values.popleft()
            if not values:
                _requests.pop(key, None)
    return True


def _enforce_rate_limit(request: Request) -> None:
    client_key = request.client.host if request.client else "unknown"
    if not _allow_request(client_key):
        raise HTTPException(
            status_code=429,
            detail="Agent API rate limit exceeded; retry after one minute.",
            headers={"Retry-After": "60"},
        )


class AgentRunBody(BaseModel):
    agent: Literal["research", "analyst", "coder", "guardian", "resonator"]
    task: str = Field(..., min_length=3, max_length=4000)
    context: Optional[str] = Field(default=None, max_length=4000)


class SwarmBody(BaseModel):
    task: str = Field(..., min_length=3, max_length=4000)
    context: Optional[str] = Field(default=None, max_length=4000)


@router.get("/api/agents")
async def agents_list(request: Request):
    _enforce_rate_limit(request)
    return {"agents": list_agents(), "swarm": "POST /api/agents/swarm"}


@router.post("/api/agents/run")
async def agents_run(body: AgentRunBody, request: Request):
    _enforce_rate_limit(request)
    return await run_agent(body.agent, body.task, body.context)


@router.post("/api/agents/swarm")
async def agents_swarm(body: SwarmBody, request: Request):
    _enforce_rate_limit(request)
    return await run_swarm(body.task, body.context)
