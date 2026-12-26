"""Authenticated CRUD API for versioned AXI world projects."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.route_auth import require_user
from app import world_store

router = APIRouter(prefix="/api/world/projects", tags=["AKSI World Projects"])


class WorldProjectCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    snapshot: dict


class WorldProjectUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    snapshot: dict


@router.on_event("startup")
async def _init_world_projects() -> None:
    world_store.init()


@router.get("")
async def list_world_projects(
    limit: int = Query(default=50, ge=1, le=100),
    authorization: str | None = Header(None),
):
    owner_id = require_user(authorization)
    return {"ok": True, "projects": world_store.list_for_owner(owner_id, limit)}


@router.post("")
async def create_world_project(
    body: WorldProjectCreate,
    authorization: str | None = Header(None),
):
    owner_id = require_user(authorization)
    title = body.title.strip()
    if not title:
        raise HTTPException(422, "title must not be blank")
    try:
        project = world_store.create(owner_id, title, body.description, body.snapshot)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True, "project": project}


@router.get("/{project_id}")
async def read_world_project(project_id: str, authorization: str | None = Header(None)):
    owner_id = require_user(authorization)
    project = world_store.get(project_id, owner_id)
    if project is None:
        raise HTTPException(404, "World project not found")
    return {"ok": True, "project": project}


@router.get("/{project_id}/versions/{version_number}")
async def read_world_project_version(
    project_id: str,
    version_number: int,
    authorization: str | None = Header(None),
):
    owner_id = require_user(authorization)
    if version_number < 1:
        raise HTTPException(404, "World project version not found")
    version = world_store.get_version(project_id, owner_id, version_number)
    if version is None:
        raise HTTPException(404, "World project version not found")
    return {"ok": True, "version": version}


@router.put("/{project_id}")
async def update_world_project(
    project_id: str,
    body: WorldProjectUpdate,
    authorization: str | None = Header(None),
):
    owner_id = require_user(authorization)
    title = body.title.strip()
    if not title:
        raise HTTPException(422, "title must not be blank")
    try:
        project = world_store.update(
            project_id,
            owner_id,
            body.expected_version,
            title,
            body.description,
            body.snapshot,
        )
    except world_store.VersionConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if project is None:
        raise HTTPException(404, "World project not found")
    return {"ok": True, "project": project}
