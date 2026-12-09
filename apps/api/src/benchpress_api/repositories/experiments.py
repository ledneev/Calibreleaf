"""Experiments, their cells and results, and the enqueue (ADR-0003, ADR-0008).

Every function takes the `OrgContext` it works in and filters by it. Status changes are
compare-and-set: they name the statuses they may start from and report whether a row
changed, so a cancel and the worker cannot overwrite each other's transitions.
"""

import uuid
from datetime import datetime

from sqlalchemy import exists, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models import Experiment, ExperimentCell, Job, Prompt, PromptVersion, Result
from benchpress_api.tenancy import OrgContext


async def insert_experiment(db: AsyncSession, ctx: OrgContext, experiment: Experiment) -> bool:
    """Insert unless an experiment with this id exists already; True if inserted.

    The id is the client's, so a repeated create is a primary-key conflict. A concurrent
    repeat waits on the first insert's key lock and then does nothing.
    """
    assert experiment.org_id == ctx.org_id
    inserted = await db.scalar(
        pg_insert(Experiment)
        .values(
            id=experiment.id,
            org_id=experiment.org_id,
            project_id=experiment.project_id,
            dataset_id=experiment.dataset_id,
            name=experiment.name,
            status=experiment.status,
            created_by=experiment.created_by,
            created_at=experiment.created_at,
        )
        .on_conflict_do_nothing(index_elements=[Experiment.id])
        .returning(Experiment.id)
    )
    return inserted is not None


async def insert_cell(db: AsyncSession, ctx: OrgContext, cell: ExperimentCell) -> None:
    assert cell.org_id == ctx.org_id
    db.add(cell)
    await db.flush()


async def enqueue(db: AsyncSession, ctx: OrgContext, cell_id: uuid.UUID) -> None:
    """Core INSERT without RETURNING: the app may not read job_queue (ADR-0003); only the
    key columns, the rest are defaults (queued, no lease, no claims)."""
    await db.execute(insert(Job).values(id=uuid.uuid4(), org_id=ctx.org_id, cell_id=cell_id))


async def get(
    db: AsyncSession, ctx: OrgContext, experiment_id: uuid.UUID, *, lock: bool = False
) -> Experiment | None:
    stmt = select(Experiment).where(Experiment.org_id == ctx.org_id, Experiment.id == experiment_id)
    if lock:
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    return await db.scalar(stmt)


async def cells(
    db: AsyncSession, ctx: OrgContext, experiment_id: uuid.UUID
) -> list[ExperimentCell]:
    rows = await db.scalars(
        select(ExperimentCell)
        .where(ExperimentCell.org_id == ctx.org_id, ExperimentCell.experiment_id == experiment_id)
        .order_by(ExperimentCell.created_at, ExperimentCell.id)
        .execution_options(populate_existing=True)
    )
    return list(rows.all())


async def result_counts(db: AsyncSession, ctx: OrgContext, cell_id: uuid.UUID) -> dict[str, int]:
    rows = await db.execute(
        select(Result.status, func.count())
        .where(Result.org_id == ctx.org_id, Result.cell_id == cell_id)
        .group_by(Result.status)
    )
    return {status: count for status, count in rows}


async def results_page(
    db: AsyncSession, ctx: OrgContext, cell_id: uuid.UUID, *, offset: int, limit: int
) -> list[Result]:
    rows = await db.scalars(
        select(Result)
        .where(Result.org_id == ctx.org_id, Result.cell_id == cell_id)
        .order_by(Result.item_idx)
        .offset(offset)
        .limit(limit)
    )
    return list(rows.all())


async def prompt_version_in_project(
    db: AsyncSession, ctx: OrgContext, version_id: uuid.UUID, project_id: uuid.UUID
) -> PromptVersion | None:
    return await db.scalar(
        select(PromptVersion)
        .join(
            Prompt, (Prompt.org_id == PromptVersion.org_id) & (Prompt.id == PromptVersion.prompt_id)
        )
        .where(
            PromptVersion.org_id == ctx.org_id,
            PromptVersion.id == version_id,
            Prompt.project_id == project_id,
        )
    )


async def set_status(
    db: AsyncSession,
    ctx: OrgContext,
    experiment_id: uuid.UUID,
    *,
    from_statuses: tuple[str, ...],
    to: str,
    finished_at: datetime | None = None,
) -> bool:
    """Compare-and-set on the experiment; True if it was in one of `from_statuses`."""
    result = await db.execute(
        update(Experiment)
        .where(
            Experiment.org_id == ctx.org_id,
            Experiment.id == experiment_id,
            Experiment.status.in_(from_statuses),
        )
        .values(status=to, finished_at=finished_at)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1  # type: ignore[attr-defined]


async def set_cells_status(
    db: AsyncSession,
    ctx: OrgContext,
    experiment_id: uuid.UUID,
    *,
    from_statuses: tuple[str, ...],
    to: str,
    finished_at: datetime | None = None,
) -> None:
    """Compare-and-set on the experiment's cells (after the experiment: one lock order)."""
    await db.execute(
        update(ExperimentCell)
        .where(
            ExperimentCell.org_id == ctx.org_id,
            ExperimentCell.experiment_id == experiment_id,
            ExperimentCell.status.in_(from_statuses),
        )
        .values(status=to, finished_at=finished_at)
        .execution_options(synchronize_session=False)
    )


async def dataset_has_experiments(db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID) -> bool:
    found = await db.scalar(
        select(exists().where(Experiment.org_id == ctx.org_id, Experiment.dataset_id == dataset_id))
    )
    return bool(found)


async def has_runs_not_by(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    """Whether the project holds an experiment or a prompt someone else created (an unknown
    author counts as someone else)."""
    for model in (Experiment, Prompt):
        found = await db.scalar(
            select(
                exists().where(
                    model.org_id == ctx.org_id,
                    model.project_id == project_id,
                    or_(model.created_by.is_(None), model.created_by != user_id),
                )
            )
        )
        if found:
            return True
    return False
