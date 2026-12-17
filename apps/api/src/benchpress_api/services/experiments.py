"""Experiments: create and launch, read, cancel (ADR-0008 sections 4 and 10; ADR-0003).

Members create and read; the author or an admin/owner cancels (the rule of
`projects.can_modify`). Launching writes the experiment, its cells and their jobs in the
request's transaction, so there is never one without the others. Result rows are created
by the worker when it first claims the job.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import (
    BudgetInsufficient,
    Conflict,
    DomainError,
    ExperimentsRunning,
    Forbidden,
    NotFound,
    ProviderKeyUnavailable,
    StorageQuotaExceeded,
)
from benchpress_api.models import (
    BudgetEntry,
    Experiment,
    ExperimentCell,
    ProviderKey,
    Result,
)
from benchpress_api.repositories import checks as check_repo
from benchpress_api.repositories import datasets as datasets_repo
from benchpress_api.repositories import experiment_views
from benchpress_api.repositories import experiments as repo
from benchpress_api.repositories import projects as project_repo
from benchpress_api.repositories.experiment_views import ExperimentView
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import budget, checks, matrix, projects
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
    selection: matrix.Selection
    fingerprint: str | None
    legacy: bool


@dataclass(frozen=True, slots=True)
class Launched:
    view: ExperimentView
    created: bool  # False: a repeat of a launch that already happened


async def preview_launch(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    request: LaunchRequest,
    environment: Literal["dev", "prod"],
    settings: RunSettings,
) -> matrix.Estimate | matrix.CheckedFake | DomainError | None:
    # Do the dataset pass outside the org lock. A concurrent repeat takes precedence
    # over any later catalog/admission failure, even a failed preliminary estimate.
    priced = any(provider == "groq" for provider, _ in request.selection.models)
    if not priced and not request.selection.checks:
        return None
    if await repo.get(db, ctx, request.experiment_id) or await was_reserved(
        db, ctx, request.experiment_id
    ):
        return None
    try:
        if not priced:
            return await matrix.preflight_fake(
                db, ctx, project_id, request.selection, environment, settings
            )
        return await matrix.estimate(db, ctx, project_id, request.selection, environment, settings)
    except DomainError as exc:
        return exc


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
    quote: matrix.Estimate | matrix.CheckedFake | DomainError | None,
) -> Launched:
    if await project_repo.get_for_update(db, ctx, project_id) is None:
        raise NotFound
    if await repo.get(db, ctx, request.experiment_id):
        return Launched(await _repeat(db, ctx, project_id, request), False)
    if await was_reserved(db, ctx, request.experiment_id):
        raise Conflict
    if isinstance(quote, DomainError):
        raise quote
    selection = request.selection
    dataset = await datasets_repo.get_for_update(db, ctx, selection.dataset_id)
    if not dataset:
        raise NotFound
    _, catalog = await matrix.validate(
        db, ctx, project_id, selection, dataset, environment, run_settings
    )
    priced = catalog[selection.models[0]].price is not None
    profile = checks.Profile.from_settings(run_settings) if selection.checks else None
    if priced:
        if not isinstance(quote, matrix.Estimate) or (
            not request.legacy and request.fingerprint != quote.fingerprint
        ):
            raise Conflict
        matrix.verify(
            quote, ctx.org_id, project_id, selection, run_settings, dataset.row_count, catalog
        )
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
    else:
        expected = matrix.CheckedFake(selection, profile, dataset.row_count) if profile else None
        if quote != expected or request.fingerprint is not None:
            raise Conflict
        quote = None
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
        (used or 0) + dataset.row_count * selection.size * run_settings.stored_output_max_bytes
        > run_settings.org_storage_quota_bytes
    ):
        raise StorageQuotaExceeded
    experiment = Experiment(
        id=request.experiment_id,
        org_id=ctx.org_id,
        project_id=project_id,
        dataset_id=dataset.id,
        name=request.name,
        check_count=len(selection.checks),
        check_profile=profile.model_dump(mode="json") if profile else None,
        status="queued",
        created_by=ctx.user_id,
        created_at=now,
    )
    try:
        inserted = await repo.insert_experiment(db, ctx, experiment)
        if not inserted:
            return Launched(view=await _repeat(db, ctx, project_id, request), created=False)
        await check_repo.create(db, ctx, experiment.id, selection.checks)
        for provider, model, version_id in selection.combinations:
            estimated = quote.cells[provider, model, version_id] if quote else None
            cell = ExperimentCell(
                id=uuid.uuid4(),
                org_id=ctx.org_id,
                experiment_id=experiment.id,
                prompt_version_id=version_id,
                reservation_id=uuid.uuid4() if estimated else None,
                reserved_usd=estimated.reserve if estimated else None,
                snapshot=estimated.terms.model_dump(mode="json") if estimated else None,
                provider=provider,
                model=model,
                max_output_tokens=selection.max_output_tokens,
                status="queued",
                created_at=now,
            )
            await repo.insert_cell(db, ctx, cell)
            if estimated:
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
        view=await experiment_views.read(db, ctx, experiment.id),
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
    view = await experiment_views.read(db, ctx, existing.id)
    selection = request.selection
    expected = [(p, m, v, selection.max_output_tokens) for p, m, v in selection.combinations]
    actual = sorted(
        (
            item.cell.provider,
            item.cell.model,
            item.cell.prompt_version_id,
            item.cell.max_output_tokens,
        )
        for item in view.cells
    )
    if (
        existing.dataset_id != selection.dataset_id
        or expected != actual
        or view.checks != selection.checks
    ):
        raise Conflict
    return view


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
    return await experiment_views.read(db, ctx, experiment.id)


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
