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


async def get_for_update(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID
) -> Project | None:
    """Lock the project row for deletion or writes to project resources.

    FOR UPDATE conflicts with the FOR KEY SHARE that an in-progress upload's foreign key
    check holds, so it waits for that upload to commit or roll back. Rows that fail the
    UPDATE policy are silently left out of FOR UPDATE (ADR-0004); projects_tenant has no
    FOR clause and covers UPDATE, so None means the project is not in this organization.
    """
    return await db.scalar(
        select(Project)
        .where(Project.org_id == ctx.org_id, Project.id == project_id)
        .with_for_update()
    )


async def delete_one(db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID) -> None:
    await db.execute(
        delete(Project)
        .where(Project.org_id == ctx.org_id, Project.id == project_id)
        .execution_options(synchronize_session=False)
    )
