"""Projects. Members read and create; the author or an admin/owner edits and deletes
(decision R13; stage plan, projects decisions 4-6)."""

import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import (
    ExperimentsRunning,
    Forbidden,
    NameTaken,
    NotFound,
    ProjectHasForeignDatasets,
    ProjectHasForeignRuns,
)
from benchpress_api.models import Project
from benchpress_api.repositories import datasets, experiments, projects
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
    """Deleting a project deletes its datasets (cascade). An admin/owner may do that to
    anyone's; the author, as a member, only while every dataset in it is their own
    (projects decision 5), or a member could delete others' datasets through it.

    The project row is locked first and the datasets are checked after the lock is held:
    otherwise an upload still in progress is not seen by the check, and the cascade then
    deletes it once it commits (security review of PR #12, M3).
    """
    project = await projects.get_for_update(db, ctx, project_id)
    if project is None:
        raise NotFound
    if not can_modify(ctx, project.created_by):
        raise Forbidden
    if not ctx.role.at_least(Role.ADMIN) and await datasets.has_datasets_not_by(
        db, ctx, project_id, ctx.user_id
    ):
        raise ProjectHasForeignDatasets
    # The same rule for experiments and prompts (plan review M4): otherwise a member could
    # delete other members' runs through their own project.
    if not ctx.role.at_least(Role.ADMIN) and await experiments.has_runs_not_by(
        db, ctx, project_id, ctx.user_id
    ):
        raise ProjectHasForeignRuns
    active = await db.scalar(
        text("""SELECT EXISTS(SELECT FROM experiments e JOIN experiment_cells c
        ON (c.org_id,c.experiment_id)=(e.org_id,e.id) WHERE e.org_id=:org AND e.project_id=:project
        AND (e.status IN ('queued','running','cancelling') OR (c.reservation_id IS NOT NULL
            AND NOT EXISTS
        (SELECT FROM budget_ledger l WHERE l.org_id=c.org_id AND
            l.reservation_id=c.reservation_id AND l.kind='release'))))"""),
        {"org": ctx.org_id, "project": project_id},
    )
    if active:
        raise ExperimentsRunning
    await projects.delete_one(db, ctx, project_id)
