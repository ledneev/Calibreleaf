"""Projects. Members read and create; the author or an admin/owner edits and deletes
(decision R13; stage plan, projects decisions 4-6)."""

import uuid
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import Forbidden, NameTaken, NotFound
from benchpress_api.models import Project
from benchpress_api.repositories import projects
from benchpress_api.tenancy import OrgContext, Role

_NAME_UNIQUE = "uq_projects_org_id_name"


async def _flush(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == _NAME_UNIQUE:
            raise NameTaken from None
        raise


def can_modify(ctx: OrgContext, created_by: uuid.UUID | None) -> bool:
    """The author, or anyone who may manage the organization's data."""
    return ctx.role.at_least(Role.ADMIN) or created_by == ctx.user_id


async def list_all(db: AsyncSession, ctx: OrgContext) -> list[Project]:
    return await projects.list_all(db, ctx)


async def get(db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID) -> Project:
    project = await projects.get(db, ctx, project_id)
    if project is None:
        raise NotFound
    return project


async def create(
    db: AsyncSession, ctx: OrgContext, *, name: str, description: str, now: datetime
) -> Project:
    project = Project(
        id=uuid.uuid4(),
        org_id=ctx.org_id,
        name=name,
        description=description,
        created_by=ctx.user_id,
        created_at=now,
    )
    db.add(project)
    await _flush(db)
    return project


async def update(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    *,
    name: str | None,
    description: str | None,
) -> Project:
    project = await get(db, ctx, project_id)
    if not can_modify(ctx, project.created_by):
        raise Forbidden
    if name is not None:
        project.name = name
    if description is not None:
        project.description = description
    await _flush(db)
    return project


async def delete(db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID) -> None:
    project = await get(db, ctx, project_id)
    if not can_modify(ctx, project.created_by):
        raise Forbidden
    await projects.delete_one(db, ctx, project_id)
