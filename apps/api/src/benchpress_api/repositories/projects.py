"""Projects of one organization. Every function takes the `OrgContext` it works in."""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models import Project
from benchpress_api.tenancy import OrgContext


async def list_all(db: AsyncSession, ctx: OrgContext) -> list[Project]:
    rows = await db.scalars(
        select(Project).where(Project.org_id == ctx.org_id).order_by(Project.name, Project.id)
    )
    return list(rows.all())


async def get(db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID) -> Project | None:
    return await db.scalar(
        select(Project).where(Project.org_id == ctx.org_id, Project.id == project_id)
    )


async def delete_one(db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID) -> None:
    await db.execute(
        delete(Project)
        .where(Project.org_id == ctx.org_id, Project.id == project_id)
        .execution_options(synchronize_session=False)
    )
