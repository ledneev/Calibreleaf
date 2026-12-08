"""Projects of an organization."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Request, status
from pydantic import BaseModel

from benchpress_api.auth import CsrfProtectedSession
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.models import Project
from benchpress_api.org_access import MemberContext
from benchpress_api.routers.budget import check_session, lock_writer
from benchpress_api.services import projects
from benchpress_api.validation import Description, DisplayName

router = APIRouter(prefix="/api/orgs/{org_id}/projects", tags=["projects"])


class ProjectIn(BaseModel):
    name: DisplayName
    description: Description = ""


class ProjectPatch(BaseModel):
    name: DisplayName | None = None
    description: Description | None = None


class ProjectOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    created_by: uuid.UUID | None
    created_at: datetime


def _out(project: Project) -> ProjectOut:
    return ProjectOut(
        id=project.id,
        name=project.name,
        description=project.description,
        created_by=project.created_by,
        created_at=project.created_at,
    )


@router.get("")
async def list_projects(ctx: MemberContext, db: DbSession) -> list[ProjectOut]:
    return [_out(p) for p in await projects.list_all(db, ctx)]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectIn, ctx: MemberContext, _csrf: CsrfProtectedSession, db: DbSession
) -> ProjectOut:
    project = await projects.create(
        db, ctx, name=body.name, description=body.description, now=utc_now()
    )
    return _out(project)


@router.get("/{project_id}")
async def get_project(project_id: uuid.UUID, ctx: MemberContext, db: DbSession) -> ProjectOut:
    return _out(await projects.get(db, ctx, project_id))


@router.patch("/{project_id}")
async def update_project(
    project_id: uuid.UUID,
    body: ProjectPatch,
    ctx: MemberContext,
    _csrf: CsrfProtectedSession,
    db: DbSession,
) -> ProjectOut:
    """The author or an admin/owner."""
    project = await projects.update(
        db, ctx, project_id, name=body.name, description=body.description
    )
    return _out(project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: uuid.UUID,
    request: Request,
    ctx: MemberContext,
    current: CsrfProtectedSession,
    db: DbSession,
) -> None:
    """The author or an admin/owner."""
    ctx = await lock_writer(db, request, current, ctx)
    await projects.delete(db, ctx, project_id)
    await check_session(db, request, current)
