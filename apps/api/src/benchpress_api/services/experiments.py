"""Experiments: create and launch, read, cancel (ADR-0008 sections 4 and 10; ADR-0003).

Members create and read; the author or an admin/owner cancels (the rule of
`projects.can_modify`). Launching writes the experiment, its cell and the job in the
request's transaction, so there is never one without the others. Result rows are created
by the worker when it first claims the job.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import (
    Conflict,
    Forbidden,
    MaxOutputTokensTooLarge,
    ModelUnavailable,
    NotFound,
    PromptColumnMissing,
)
from benchpress_api.models import Dataset, Experiment, ExperimentCell, Result
from benchpress_api.repositories import datasets as datasets_repo
from benchpress_api.repositories import experiments as repo
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import models_catalog, projects
from benchpress_api.tenancy import OrgContext

TERMINAL = ("cancelled", "completed", "completed_with_errors", "failed")
# A parent deleted between the checks and the insert (a racing project delete).
_PARENT_FKS = {
    "fk_experiments_org_id_projects",
    "fk_experiments_org_id_datasets",
    "fk_experiment_cells_org_id_prompt_versions",
    "fk_experiment_cells_org_id_experiments",
}


@dataclass(frozen=True, slots=True)
class LaunchRequest:
    experiment_id: uuid.UUID
    name: str
    dataset_id: uuid.UUID
    prompt_version_id: uuid.UUID
    provider: str
    model: str
    max_output_tokens: int


@dataclass(frozen=True, slots=True)
class ExperimentView:
    experiment: Experiment
    cell: ExperimentCell
    counts: dict[str, int]
    total: int


@dataclass(frozen=True, slots=True)
class Launched:
    view: ExperimentView
    created: bool  # False: a repeat of a launch that already happened


def _same_launch(cell: ExperimentCell, experiment: Experiment, request: LaunchRequest) -> bool:
    return (
        experiment.dataset_id,
        cell.prompt_version_id,
        cell.provider,
        cell.model,
        cell.max_output_tokens,
    ) == (
        request.dataset_id,
        request.prompt_version_id,
        request.provider,
        request.model,
        request.max_output_tokens,
    )


async def launch(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    request: LaunchRequest,
    *,
    environment: Literal["dev", "prod"],
    run_settings: RunSettings,
    now: datetime,
) -> Launched:
    spec = models_catalog.find(environment, request.provider, request.model)
    if spec is None:
        raise ModelUnavailable
    if request.max_output_tokens > models_catalog.output_limit(spec, run_settings):
        raise MaxOutputTokensTooLarge
    await projects.get(db, ctx, project_id)  # NotFound for another org's or a missing one
    dataset = await datasets_repo.get(db, ctx, request.dataset_id)
    if dataset is None or dataset.project_id != project_id:
        raise NotFound
    version = await repo.prompt_version_in_project(db, ctx, request.prompt_version_id, project_id)
    if version is None:
        raise NotFound
    if not set(version.variables) <= set(dataset.columns):
        raise PromptColumnMissing

    experiment = Experiment(
        id=request.experiment_id,
        org_id=ctx.org_id,
        project_id=project_id,
        dataset_id=dataset.id,
        name=request.name,
        status="queued",
        created_by=ctx.user_id,
        created_at=now,
    )
    try:
        inserted = await repo.insert_experiment(db, ctx, experiment)
        if not inserted:
            return Launched(view=await _repeat(db, ctx, project_id, request), created=False)
        cell = ExperimentCell(
            id=uuid.uuid4(),
            org_id=ctx.org_id,
            experiment_id=experiment.id,
            prompt_version_id=version.id,
            provider=spec.provider,
            model=spec.model,
            max_output_tokens=request.max_output_tokens,
            status="queued",
            created_at=now,
        )
        await repo.insert_cell(db, ctx, cell)
        await repo.enqueue(db, ctx, cell.id)
    except IntegrityError as exc:
        if violated_constraint(exc) in _PARENT_FKS:
            raise NotFound from None
        raise
    return Launched(
        view=ExperimentView(experiment=experiment, cell=cell, counts={}, total=dataset.row_count),
        created=True,
    )


async def _repeat(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID, request: LaunchRequest
) -> ExperimentView:
    """The id exists. The same launch again answers with it; anything else is a conflict,
    including an id this organization cannot see (it is not theirs to reuse)."""
    existing = await repo.get(db, ctx, request.experiment_id)
    if existing is None or existing.project_id != project_id:
        raise Conflict
    view = await _view(db, ctx, existing)
    if not _same_launch(view.cell, existing, request):
        raise Conflict
    return view


async def _view(db: AsyncSession, ctx: OrgContext, experiment: Experiment) -> ExperimentView:
    cells = await repo.cells(db, ctx, experiment.id)
    if len(cells) != 1:  # one cell per experiment in this stage
        raise RuntimeError(f"experiment has {len(cells)} cells")
    dataset: Dataset | None = await datasets_repo.get(db, ctx, experiment.dataset_id)
    if dataset is None:  # the composite key makes this impossible while the row exists
        raise NotFound
    counts = await repo.result_counts(db, ctx, cells[0].id)
    return ExperimentView(
        experiment=experiment, cell=cells[0], counts=counts, total=dataset.row_count
    )


async def get(db: AsyncSession, ctx: OrgContext, experiment_id: uuid.UUID) -> ExperimentView:
    experiment = await repo.get(db, ctx, experiment_id)
    if experiment is None:
        raise NotFound
    return await _view(db, ctx, experiment)


async def results_page(
    db: AsyncSession, ctx: OrgContext, experiment_id: uuid.UUID, *, offset: int, limit: int
) -> tuple[ExperimentView, list[Result]]:
    view = await get(db, ctx, experiment_id)
    page = await repo.results_page(db, ctx, view.cell.id, offset=offset, limit=limit)
    return view, page


async def cancel(
    db: AsyncSession, ctx: OrgContext, experiment_id: uuid.UUID, *, now: datetime
) -> ExperimentView:
    """Stop an experiment (ADR-0008 section 10).

    Queued: cancelled at once, here, since no worker owns it yet. Running: `cancelling`,
    and the worker stops between calls. Anything else (cancelling or finished): nothing
    changes, the answer is the current state. Each step is compare-and-set on the status
    it starts from, experiment before cells, so a worker that claims the job or finishes
    the cell at the same moment wins or loses cleanly.
    """
    experiment = await repo.get(db, ctx, experiment_id, lock=True)
    if experiment is None:
        raise NotFound
    if not projects.can_modify(ctx, experiment.created_by):
        raise Forbidden
    if await repo.set_status(
        db, ctx, experiment_id, from_statuses=("queued",), to="cancelled", finished_at=now
    ):
        await repo.set_cells_status(
            db, ctx, experiment_id, from_statuses=("queued",), to="cancelled", finished_at=now
        )
    else:
        await repo.set_status(db, ctx, experiment_id, from_statuses=("running",), to="cancelling")
    await db.refresh(experiment)
    return await _view(db, ctx, experiment)
