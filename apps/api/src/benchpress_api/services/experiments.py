"""Experiments: create and launch, read, cancel (ADR-0008 sections 4 and 10; ADR-0003).

Members create and read; the author or an admin/owner cancels (the rule of
`projects.can_modify`). Launching writes the experiment, its cell and the job in the
request's transaction, so there is never one without the others. Result rows are created
by the worker when it first claims the job.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import (
    BudgetInsufficient,
    Conflict,
    ExperimentsRunning,
    Forbidden,
    MaxOutputTokensTooLarge,
    ModelUnavailable,
    NotFound,
    PromptColumnMissing,
    ProviderKeyUnavailable,
    RequestExceedsTpm,
    StorageQuotaExceeded,
)
from benchpress_api.models import (
    BudgetEntry,
    Dataset,
    Experiment,
    ExperimentCell,
    ProviderKey,
    Result,
)
from benchpress_api.repositories import datasets as datasets_repo
from benchpress_api.repositories import experiments as repo
from benchpress_api.repositories import projects as project_repo
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import budget, models_catalog, projects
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
    finance: dict[str, Decimal | None] | None = None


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


@dataclass(frozen=True)
class Estimate:
    terms: budget.ReservationTerms
    reserve: Decimal
    count: int
    limiter_total: int
    limiter_largest: int


async def estimate(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    request: LaunchRequest,
    environment: Literal["dev", "prod"],
    settings: RunSettings,
) -> Estimate:
    await projects.get(db, ctx, project_id)
    dataset = await datasets_repo.get(db, ctx, request.dataset_id)
    version = await repo.prompt_version_in_project(db, ctx, request.prompt_version_id, project_id)
    if not dataset or dataset.project_id != project_id or not version:
        raise NotFound
    if not set(version.variables) <= set(dataset.columns):
        raise PromptColumnMissing
    spec = models_catalog.find(environment, request.provider, request.model, settings)
    if not spec or not spec.price:
        raise ModelUnavailable
    price = spec.price
    if request.max_output_tokens > models_catalog.output_limit(spec, settings):
        raise MaxOutputTokensTooLarge
    if not price.tpm or request.max_output_tokens > price.tpm:
        raise RequestExceedsTpm
    terms = budget.ReservationTerms(
        version=spec.version,
        model=price,
        max_output=request.max_output_tokens,
        overhead=settings.budget_overhead_tokens_default
        if price.budget_overhead_tokens is None
        else price.budget_overhead_tokens,
        limiter_overhead=settings.limiter_overhead_tokens_default
        if price.limiter_overhead_tokens is None
        else price.limiter_overhead_tokens,
        output_bytes=settings.stored_output_max_bytes,
        input_bytes=settings.rendered_prompt_max_bytes,
        max_calls=settings.max_calls_per_experiment,
    )
    reserve, limiter_total, limiter_largest = await budget.estimate_rows(
        db, ctx, dataset.id, dataset.row_count, version.system, version.user_template, terms
    )
    return Estimate(terms, reserve, dataset.row_count, limiter_total, limiter_largest)


async def was_reserved(db: AsyncSession, ctx: OrgContext, experiment_id: uuid.UUID) -> bool:
    return (
        await db.scalar(
            select(BudgetEntry.id).where(
                BudgetEntry.org_id == ctx.org_id,
                BudgetEntry.experiment_id == experiment_id,
                BudgetEntry.subtype == "original",
            )
        )
        is not None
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
    quote: Estimate | None = None,
) -> Launched:
    if await project_repo.get_for_update(db, ctx, project_id) is None:
        raise NotFound
    if await repo.get(db, ctx, request.experiment_id):
        return Launched(await _repeat(db, ctx, project_id, request), False)
    if await was_reserved(db, ctx, request.experiment_id):
        raise Conflict
    spec = models_catalog.find(environment, request.provider, request.model, run_settings)
    if spec is None:
        raise ModelUnavailable
    if request.max_output_tokens > models_catalog.output_limit(spec, run_settings):
        raise MaxOutputTokensTooLarge
    dataset = await datasets_repo.get_for_update(db, ctx, request.dataset_id)
    if dataset is None or dataset.project_id != project_id:
        raise NotFound
    version = await repo.prompt_version_in_project(db, ctx, request.prompt_version_id, project_id)
    if version is None:
        raise NotFound
    if not set(version.variables) <= set(dataset.columns):
        raise PromptColumnMissing

    if spec.price:
        if (
            not quote
            or quote.count != dataset.row_count
            or quote.terms.model != spec.price
            or quote.terms.version != spec.version
        ):
            raise Conflict
        if (
            not await budget.lock_pool(db, ctx.org_id)
            or (await budget.summary(db, ctx.org_id)).available_usd < quote.reserve
        ):
            raise BudgetInsufficient
        key = (
            await db.execute(
                select(ProviderKey.id, ProviderKey.revision, ProviderKey.status)
                .where(ProviderKey.org_id == ctx.org_id, ProviderKey.provider == "groq")
                .with_for_update()
            )
        ).one_or_none()
        if (
            not key
            or key.status == "invalid"
            or (ctx.org_id, key.id, key.revision) not in run_settings.groq_free_revisions
        ):
            raise ProviderKeyUnavailable
    if quote or run_settings.groq_launch_enabled:
        used = await db.scalar(
            text("""
            SELECT coalesce(sum(CASE WHEN e.status IN ('queued','running','cancelling') THEN
                d.row_count::bigint * coalesce((c.snapshot->>'output_bytes')::bigint,:cap)
                ELSE (SELECT coalesce(sum(octet_length(r.output_text)),0) FROM results r
                      WHERE r.org_id=e.org_id AND r.cell_id=c.id) END),0)
            FROM experiments e JOIN datasets d ON (d.org_id,d.id)=(e.org_id,e.dataset_id)
            JOIN experiment_cells c ON (c.org_id,c.experiment_id)=(e.org_id,e.id) WHERE
                e.org_id=:org
        """),
            {"org": ctx.org_id, "cap": run_settings.stored_output_max_bytes},
        )
        if (
            (used or 0) + dataset.row_count * run_settings.stored_output_max_bytes
            > run_settings.org_storage_quota_bytes
        ):
            raise StorageQuotaExceeded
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
            reservation_id=uuid.uuid4() if quote else None,
            reserved_usd=quote.reserve if quote else None,
            snapshot=quote.terms.model_dump(mode="json") if quote else None,
            provider=spec.provider,
            model=spec.model,
            max_output_tokens=request.max_output_tokens,
            status="queued",
            created_at=now,
        )
        await repo.insert_cell(db, ctx, cell)
        if quote:
            await db.execute(
                text("""INSERT INTO budget_ledger
                (id,org_id,kind,subtype,amount_usd,actor_user_id,reservation_id,experiment_id,cell_id,snapshot)
                SELECT reservation_id,org_id,'reserve','original',reserved_usd,:actor,
                    reservation_id,experiment_id,id,snapshot
                FROM experiment_cells WHERE org_id=:org AND id=:cell"""),
                {"org": ctx.org_id, "actor": ctx.user_id, "cell": cell.id},
            )
        await repo.enqueue(db, ctx, cell.id)
    except IntegrityError as exc:
        if violated_constraint(exc) in _PARENT_FKS:
            raise NotFound from None
        raise
    return Launched(
        view=await _view(db, ctx, experiment),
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
    finance = None
    if cells[0].reservation_id:
        rows = await db.execute(
            text("""SELECT
            sum(amount_usd) FILTER(WHERE kind='release') released_usd,
            coalesce(sum(amount_usd) FILTER(WHERE subtype='overrun'),0) overrun_usd,
            coalesce(sum(amount_usd) FILTER(WHERE basis='measured'),0) measured_usd,
            coalesce(sum(amount_usd) FILTER(WHERE basis='estimated'),0) estimated_usd
            FROM budget_ledger WHERE org_id=:org AND reservation_id=:res"""),
            {"org": ctx.org_id, "res": cells[0].reservation_id},
        )
        finance = dict(rows.mappings().one())
    return ExperimentView(
        experiment=experiment,
        cell=cells[0],
        counts=counts,
        total=dataset.row_count,
        finance=finance,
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
    if experiment.status == "queued":
        for cell in await repo.cells(db, ctx, experiment_id):
            if cell.reservation_id:
                chargeable = await db.scalar(
                    select(Result.id)
                    .where(
                        Result.org_id == ctx.org_id,
                        Result.cell_id == cell.id,
                        (Result.attempts > 0) | Result.cost_basis.in_(("estimated", "measured")),
                    )
                    .limit(1)
                )
                if chargeable:
                    raise Conflict
                await db.execute(
                    text("""INSERT INTO budget_ledger(org_id,kind,actor_user_id,amount_usd,
                        reservation_id,experiment_id,cell_id)
                    SELECT org_id,'release',:actor,amount_usd,id,experiment_id,cell_id FROM
                        budget_ledger
                    WHERE org_id=:org AND id=:res AND subtype='original'"""),
                    {"org": ctx.org_id, "actor": ctx.user_id, "res": cell.reservation_id},
                )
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


async def delete_terminal(db: AsyncSession, ctx: OrgContext, experiment_id: uuid.UUID) -> None:
    experiment = await repo.get(db, ctx, experiment_id, lock=True)
    if experiment is None:
        raise NotFound
    if not projects.can_modify(ctx, experiment.created_by):
        raise Forbidden
    if experiment.status not in TERMINAL:
        raise ExperimentsRunning
    try:
        await db.execute(
            delete(Experiment).where(
                Experiment.org_id == ctx.org_id, Experiment.id == experiment_id
            )
        )
    except IntegrityError as exc:
        if violated_constraint(exc) == "experiment_open":
            raise ExperimentsRunning from None
        raise
