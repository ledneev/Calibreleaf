"""Experiments: launch a matrix, read its status and rows, cancel (ADR-0008).

Statuses and row codes are closed sets (Literal), so the generated client types them.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from itertools import groupby
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import func, select

from benchpress_api.auth import CsrfProtectedSession, CurrentSessionDep, RunSettingsDep, SettingsDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession, ReadOnlySession
from benchpress_api.models import Result
from benchpress_api.org_access import MemberContext, MemberPrecheck, enter_checked
from benchpress_api.repositories import experiment_views as views
from benchpress_api.repositories.experiment_views import ExperimentView
from benchpress_api.request_body import body_schema, read_json
from benchpress_api.routers.budget import check_session, lock_writer
from benchpress_api.services import budget, experiments, matrix, models_catalog
from benchpress_api.services import checks as criteria
from benchpress_api.services import experiment_history as history
from benchpress_api.services.experiments import LaunchRequest
from benchpress_api.services.pricing import Prices
from benchpress_api.tenancy import Role
from benchpress_api.validation import DisplayName

router = APIRouter(prefix="/api/orgs/{org_id}", tags=["experiments"])
models_router = APIRouter(prefix="/api/models", tags=["experiments"])

MAX_OFFSET = 2**31 - 1

ExperimentStatus = Literal[
    "draft",
    "queued",
    "running",
    "cancelling",
    "cancelled",
    "completed",
    "completed_with_errors",
    "failed",
]
CellStatus = Literal[
    "queued", "running", "completed", "completed_with_errors", "failed", "cancelled"
]
ResultStatus = Literal[
    "pending", "running", "succeeded", "failed", "unknown", "cancelled", "not_run"
]
CellErrorCode = Literal[
    "job_attempts_exhausted",
    "model_unavailable",
    "provider_limit_wait_too_long",
    "request_refused_by_provider",
    "budget_exhausted",
    "cap_exhausted",
    "provider_key_unavailable",
    "rate_limit_daily_exhausted",
]
ResultErrorCode = Literal[
    "provider_unavailable",
    "rate_limited",
    "request_refused_by_provider",
    "retry_exhausted",
    "provider_unreachable",
    "outcome_unknown",
    "request_rejected",
    "provider_response_invalid",
    "provider_key_rejected",
    "model_unavailable",
    "unexpected_redirect",
    "invalid_request",
    "provider_capacity",
]
RESULT_STATUSES: tuple[ResultStatus, ...] = (
    "pending",
    "running",
    "succeeded",
    "failed",
    "unknown",
    "cancelled",
    "not_run",
)


class ModelOut(BaseModel):
    provider: str
    model: str
    max_output_tokens: int = Field(description="The highest max_output_tokens allowed.")


class ModelKey(BaseModel, extra="forbid"):
    provider: str = Field(max_length=100)
    model: str = Field(max_length=200)


class LegacySelection(ModelKey):
    dataset_id: uuid.UUID
    prompt_version_id: uuid.UUID
    max_output_tokens: int = Field(ge=1, le=2**31 - 1)

    def selection(self) -> matrix.Selection:
        return matrix.Selection(
            self.dataset_id,
            ((self.provider, self.model),),
            (self.prompt_version_id,),
            self.max_output_tokens,
        )


class LegacyEstimate(LegacySelection):
    # Existing API users also submit the complete scalar launch payload for an estimate.
    id: uuid.UUID | None = None
    name: DisplayName | None = None


class MatrixSelection(BaseModel, extra="forbid"):
    dataset_id: uuid.UUID
    models: list[ModelKey] = Field(min_length=1, max_length=12)
    prompt_version_ids: list[uuid.UUID] = Field(min_length=1, max_length=12)
    max_output_tokens: int = Field(ge=1, le=2**31 - 1, strict=True)
    checks: list[criteria.Check] = Field(
        default_factory=list[criteria.Check], max_length=criteria.MAX_CHECKS
    )

    def selection(self) -> matrix.Selection:
        return matrix.Selection(
            self.dataset_id,
            tuple((m.provider, m.model) for m in self.models),
            tuple(self.prompt_version_ids),
            self.max_output_tokens,
            tuple(self.checks),
        )


class ExperimentIn(LegacySelection):
    id: uuid.UUID
    name: DisplayName


class MatrixLaunch(MatrixSelection):
    id: uuid.UUID = Field(description="Client UUID. A matching replay returns 200, a change 409.")
    name: DisplayName
    estimate_fingerprint: str | None = Field(
        default=None,
        pattern="^[a-f0-9]{64}$",
        description="Required for priced models. Use the reviewed estimate for this selection.",
    )


LAUNCH_BODY: TypeAdapter[ExperimentIn | MatrixLaunch] = TypeAdapter(ExperimentIn | MatrixLaunch)
ESTIMATE_BODY: TypeAdapter[LegacyEstimate | MatrixSelection] = TypeAdapter(
    LegacyEstimate | MatrixSelection
)


class CellEstimateOut(ModelKey):
    prompt_version_id: uuid.UUID
    max_calls: int
    max_tokens: int
    nominal_reserve_usd: Decimal


class EstimateOut(BaseModel):
    fingerprint: str
    cell_count: int
    base_calls: int
    row_authorization_cap: int
    cells: list[CellEstimateOut]
    rows: int
    max_calls: int
    max_tokens: int
    nominal_reserve_usd: Decimal
    price_table_version: int
    estimated_seconds: int
    warnings: list[str]


class ExperimentListCost(BaseModel):
    state: history.CostState
    nominal_usd: Decimal | None
    measured_usd: Decimal | None
    estimated_usd: Decimal | None
    has_unavailable_cost: bool


class QualityOut(BaseModel, from_attributes=True):
    """Quality = passed/planned, coverage = evaluated/planned. Pass rate uses evaluated."""

    planned: int
    evaluated: int
    passed: int
    failed: int
    not_evaluated: int
    evaluator_error_rows: int
    limit_rows: int
    incomplete_rows: int


class CheckOut(BaseModel):
    position: int = Field(description="One-based position in the experiment's ordered AND.")
    spec: criteria.Check


class CellOut(BaseModel):
    quality: QualityOut | None = Field(description="Null when no checks were requested.")
    prompt_name: str
    version: int
    total: int
    counts: dict[ResultStatus, int]
    unstarted_rows: int
    cost: ExperimentListCost

    reserved_usd: Decimal | None = None
    measured_usd: Decimal | None = None
    estimated_usd: Decimal | None = None
    overrun_usd: Decimal | None = None
    released_usd: Decimal | None = None
    id: uuid.UUID
    prompt_version_id: uuid.UUID
    provider: str
    model: str
    max_output_tokens: int
    status: CellStatus
    error_code: CellErrorCode | None
    finished_at: datetime | None


class ExperimentOut(BaseModel):
    check_profile: criteria.Profile | None
    checks: list[CheckOut]
    id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    name: str
    status: ExperimentStatus
    created_by: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None
    cell: CellOut | None = Field(description="Legacy projection for a one-cell run.")
    cells: list[CellOut]
    dataset_rows: int
    cell_count: int
    total: int = Field(description="Planned result positions across all cells.")
    counts: dict[ResultStatus, int]
    resolved_rows: int
    unstarted_rows: int = Field(description="Positions cancelled before row initialization.")
    cost: ExperimentListCost
    reserved_usd: Decimal | None
    released_usd: Decimal | None
    overrun_usd: Decimal | None
    open_reserved_usd: Decimal | None
    open_reservations: int


class ExperimentListAuthor(BaseModel):
    kind: history.AuthorKind
    label: str | None


class ExperimentListItem(BaseModel):
    id: uuid.UUID
    name: str
    status: ExperimentStatus
    created_at: datetime
    dataset_id: uuid.UUID
    dataset_name: str
    author: ExperimentListAuthor
    provider: str | None
    model: str | None
    models: list[ModelKey]
    dataset_rows: int
    model_count: int
    version_count: int
    cell_count: int
    unstarted_rows: int
    open_reservations: int
    resolved_rows: int
    total_rows: int
    cost: ExperimentListCost


class ExperimentListPage(BaseModel):
    items: list[ExperimentListItem]
    next_cursor: str | None
    prev_cursor: str | None


class CheckResultOut(BaseModel, from_attributes=True):
    position: int
    passed: bool | None
    detail_code: criteria.Detail | None


EvaluationState = Literal["passed", "failed", "not_evaluated"]


class ResultOut(BaseModel):
    evaluation_state: EvaluationState | None
    check_results: list[CheckResultOut]
    nominal_cost_usd: Decimal | None = None
    cost_basis: Literal["measured", "estimated", "zero", "fake"] | None = None
    row_estimate_usd: Decimal | None = None
    estimated_input_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    price_table_version: int | None = None
    prices: Prices | None = None
    request_id: str | None = None
    empty_truncated: bool | None = None
    timings: dict[str, float | None] | None = None
    http_status: int | None = None
    item_idx: int
    status: ResultStatus
    attempts: int
    output_text: str | None = Field(description="Untrusted model output: show as text only.")
    output_truncated: bool
    finish_reason: str | None
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int | None
    error_code: ResultErrorCode | None
    started_at: datetime | None
    finished_at: datetime | None


class CellLatencyOut(BaseModel):
    cell_id: uuid.UUID
    observed: int = Field(ge=0, description="Succeeded rows with a recorded duration.")
    p50_ms: int | None = Field(
        ge=0, description="Lower median in ms over these rows, null without observations."
    )


class ResultsPage(BaseModel):
    latencies: list[CellLatencyOut] = Field(
        description="One summary per configuration across all pages in this snapshot."
    )
    experiment: ExperimentOut
    selected_cell_id: uuid.UUID
    offset: int
    items: list[ResultOut]


def _cost(cost: history.HistoryCost) -> ExperimentListCost:
    return ExperimentListCost(
        state=cost.state,
        nominal_usd=cost.nominal_usd,
        measured_usd=cost.measured_usd,
        estimated_usd=cost.estimated_usd,
        has_unavailable_cost=cost.has_unavailable_cost,
    )


def _cell(item: views.CellView) -> CellOut:
    c, stats = item.cell, item.stats
    priced = c.reservation_id is not None
    return CellOut(
        quality=QualityOut.model_validate(item.quality) if item.quality else None,
        id=c.id,
        prompt_version_id=c.prompt_version_id,
        prompt_name=item.prompt_name,
        version=item.version,
        provider=c.provider,
        model=c.model,
        max_output_tokens=c.max_output_tokens,
        status=cast(CellStatus, c.status),
        error_code=cast(CellErrorCode | None, c.error_code),
        finished_at=c.finished_at,
        total=stats.total_rows,
        unstarted_rows=stats.unstarted,
        counts={s: item.counts[s] for s in RESULT_STATUSES},
        cost=_cost(history.cost_of(stats)),
        reserved_usd=c.reserved_usd,
        released_usd=stats.released_usd,
        overrun_usd=(stats.overrun_usd or Decimal(0)) if priced else None,
        measured_usd=(stats.measured_usd or Decimal(0)) if priced else None,
        estimated_usd=(stats.estimated_usd or Decimal(0)) if priced else None,
    )


def _out(view: ExperimentView) -> ExperimentOut:
    e = view.experiment
    cells = [_cell(item) for item in view.cells]
    stats = [item.stats for item in view.cells]
    reserved = [c.reserved_usd for c in cells if c.reserved_usd is not None]
    opened = [
        c.reserved_usd for c in cells if c.reserved_usd is not None and c.released_usd is None
    ]
    return ExperimentOut(
        checks=[CheckOut(position=i, spec=spec) for i, spec in enumerate(view.checks, 1)],
        check_profile=criteria.Profile.model_validate(e.check_profile) if e.check_profile else None,
        id=e.id,
        project_id=e.project_id,
        dataset_id=e.dataset_id,
        name=e.name,
        status=cast(ExperimentStatus, e.status),
        created_by=e.created_by,
        created_at=e.created_at,
        finished_at=e.finished_at,
        cell=cells[0] if len(cells) == 1 else None,
        cells=cells,
        cell_count=len(cells),
        dataset_rows=cells[0].total,
        total=sum(c.total for c in cells),
        counts={s: sum(c.counts[s] for c in cells) for s in RESULT_STATUSES},
        resolved_rows=sum(r.resolved_rows for r in stats),
        unstarted_rows=sum(r.unstarted for r in stats),
        cost=_cost(history.combined_cost(stats)),
        reserved_usd=sum(reserved, Decimal(0)) if reserved else None,
        open_reservations=len(opened),
        open_reserved_usd=sum(opened, Decimal(0)) if reserved else None,
        overrun_usd=sum((c.overrun_usd or Decimal(0) for c in cells), Decimal(0))
        if reserved
        else None,
        released_usd=sum((c.released_usd or Decimal(0) for c in cells), Decimal(0))
        if reserved
        else None,
    )


def _result_out(r: Result, view: ExperimentView) -> ResultOut:
    snapshot = view.selected.cell.snapshot or {}
    fake = view.selected.cell.provider == "fake"
    outcomes = view.verdicts[r.id]
    state: EvaluationState | None = None
    if view.checks:
        if len(outcomes) != len(view.checks) or any(v.passed is None for v in outcomes):
            state = "not_evaluated"
        else:
            state = "passed" if all(v.passed for v in outcomes) else "failed"
    return ResultOut(
        evaluation_state=state,
        check_results=[CheckResultOut.model_validate(v) for v in outcomes],
        nominal_cost_usd=Decimal(0) if fake else r.cost_usd,
        cost_basis="fake"
        if fake
        else cast(Literal["measured", "estimated", "zero"] | None, r.cost_basis),
        row_estimate_usd=r.row_estimate_usd,
        estimated_input_tokens=r.estimated_input_tokens,
        cached_input_tokens=r.cached_input_tokens,
        reasoning_tokens=r.reasoning_tokens,
        request_id=r.provider_request_id,
        empty_truncated=r.empty_truncated,
        timings=r.timings,
        http_status=r.http_status,
        price_table_version=snapshot.get("version"),
        prices=Prices.model_validate(snapshot["model"]["prices"]) if snapshot else None,
        item_idx=r.item_idx,
        status=cast(ResultStatus, r.status),
        attempts=r.attempts,
        output_text=r.output_text,
        output_truncated=r.output_truncated,
        finish_reason=r.finish_reason,
        input_tokens=r.input_tokens,
        output_tokens=r.output_tokens,
        latency_ms=r.latency_ms,
        error_code=cast(ResultErrorCode | None, r.error_code),
        started_at=r.started_at,
        finished_at=r.finished_at,
    )


@models_router.get("")
async def list_models(
    _current: CurrentSessionDep, settings: SettingsDep, run_settings: RunSettingsDep
) -> list[ModelOut]:
    """Models an experiment may run. Empty in production until real providers exist."""
    return [
        ModelOut(
            provider=m.provider,
            model=m.model,
            max_output_tokens=models_catalog.output_limit(m, run_settings),
        )
        for m in models_catalog.available_models(settings.environment, run_settings)
    ]


@router.get("/projects/{project_id}/experiments")
async def list_project_experiments(
    project_id: uuid.UUID,
    ctx: MemberContext,
    db: DbSession,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=50)] = 25,
    after: Annotated[str | None, Query(max_length=256, pattern=r"^[A-Za-z0-9_-]+$")] = None,
    before: Annotated[str | None, Query(max_length=256, pattern=r"^[A-Za-z0-9_-]+$")] = None,
    status: ExperimentStatus | None = None,
    dataset_id: uuid.UUID | None = None,
    q: DisplayName | None = None,
) -> ExperimentListPage:
    """Project history, newest first. Use one cursor at a time with the same filters."""
    scope = history.cursor_scope(ctx.org_id, project_id, status, dataset_id, q)
    token = after or before
    try:
        if after is not None and before is not None:
            raise ValueError("Use either after or before.")
        position = history.decode_cursor(token, scope) if token is not None else None
    except ValueError as exc:
        raise RequestValidationError(
            [
                {
                    "loc": ["query", "before" if before is not None else "after"],
                    "type": "value_error",
                    "msg": str(exc),
                }
            ]
        ) from None

    rows = await history.list_page(
        db,
        ctx,
        project_id,
        limit=limit,
        status=status,
        dataset_id=dataset_id,
        search=q,
        cursor=position,
        before=before is not None,
    )
    response.headers["Cache-Control"] = "no-store"
    if not rows:
        return ExperimentListPage(items=[], next_cursor=None, prev_cursor=None)
    first, last = rows[0], rows[-1]
    has_next, has_prev = (
        (first.has_opposite, first.has_more)
        if before is not None
        else (first.has_more, first.has_opposite)
    )
    items: list[ExperimentListItem] = []
    for _, group in groupby(rows, key=lambda row: row.id):
        cells = list(group)
        row = cells[0]
        kind, label = history.author_of(row, ctx.user_id)
        models = sorted({(c.provider, c.model) for c in cells})
        items.append(
            ExperimentListItem(
                id=row.id,
                name=row.name,
                status=cast(ExperimentStatus, row.experiment_status),
                created_at=row.created_at,
                dataset_id=row.dataset_id,
                dataset_name=row.dataset_name,
                author=ExperimentListAuthor(kind=kind, label=label),
                provider=row.provider if len(models) == 1 else None,
                model=row.model if len(models) == 1 else None,
                models=[ModelKey(provider=p, model=m) for p, m in models],
                dataset_rows=row.total_rows,
                model_count=len(models),
                cell_count=len(cells),
                version_count=len({c.prompt_version_id for c in cells}),
                resolved_rows=sum(c.resolved_rows for c in cells),
                total_rows=sum(c.total_rows for c in cells),
                unstarted_rows=sum(c.unstarted for c in cells),
                open_reservations=sum(c.reserved_usd is not None and not c.released for c in cells),
                cost=_cost(history.combined_cost(list(cells))),
            )
        )
    return ExperimentListPage(
        items=items,
        next_cursor=history.encode_cursor(last.created_at, last.id, scope) if has_next else None,
        prev_cursor=history.encode_cursor(first.created_at, first.id, scope) if has_prev else None,
    )


@router.post(
    "/projects/{project_id}/experiments",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=body_schema(LAUNCH_BODY),
    responses={200: {"model": ExperimentOut, "description": "A repeat of the same launch."}},
)
async def create_experiment(
    project_id: uuid.UUID,
    org_id: uuid.UUID,
    response: Response,
    request: Request,
    current: CsrfProtectedSession,
    _member: MemberPrecheck,
    db: DbSession,
    settings: SettingsDep,
    run_settings: RunSettingsDep,
) -> ExperimentOut:
    """Atomically queue the Cartesian product. Members launch."""
    body = await read_json(request, LAUNCH_BODY, limit=criteria.BODY_BYTES)
    ctx = await enter_checked(db, current.user, org_id, Role.MEMBER)
    spec = LaunchRequest(
        body.id,
        body.name,
        body.selection(),
        body.estimate_fingerprint if isinstance(body, MatrixLaunch) else None,
        isinstance(body, ExperimentIn),
    )
    quote = await experiments.preview_launch(
        db, ctx, project_id, spec, settings.environment, run_settings
    )
    ctx = await lock_writer(db, request, current, ctx)
    launched = await experiments.launch(
        db,
        ctx,
        project_id,
        spec,
        quote=quote,
        environment=settings.environment,
        run_settings=run_settings,
        now=utc_now(),
    )
    await check_session(db, request, current)
    if not launched.created:
        response.status_code = status.HTTP_200_OK
    return _out(launched.view)


@router.get("/experiments/{experiment_id}")
async def get_experiment(
    experiment_id: uuid.UUID, ctx: MemberContext, db: DbSession
) -> ExperimentOut:
    return _out(await views.read(db, ctx, experiment_id))


@router.get("/experiments/{experiment_id}/results")
async def list_experiment_results(
    experiment_id: uuid.UUID,
    ctx: MemberContext,
    db: DbSession,
    cell_id: uuid.UUID | None = None,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ResultsPage:
    """Rows in dataset order. The experiment comes along, so one poll shows both."""
    view = await views.read(db, ctx, experiment_id, cell_id=cell_id, offset=offset, limit=limit)
    latencies: list[CellLatencyOut] = []
    for item in view.cells:
        assert item.latency is not None
        latencies.append(
            CellLatencyOut(
                cell_id=item.cell.id,
                observed=item.latency.observed,
                p50_ms=item.latency.p50_ms,
            )
        )
    return ResultsPage(
        latencies=latencies,
        experiment=_out(view),
        selected_cell_id=view.selected.cell.id,
        offset=offset,
        items=[_result_out(r, view) for r in view.items],
    )


@router.post("/experiments/{experiment_id}/cancel")
async def cancel_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    ctx: MemberContext,
    current: CsrfProtectedSession,
    db: DbSession,
) -> ExperimentOut:
    """The author or an admin/owner. Safe to repeat: a finished experiment stays as it is."""
    ctx = await lock_writer(db, request, current, ctx)
    view = await experiments.cancel(
        db, ctx, experiment_id, now=(await db.execute(select(func.clock_timestamp()))).scalar_one()
    )
    await check_session(db, request, current)
    return _out(view)


@router.delete("/experiments/{experiment_id}", status_code=204)
async def delete_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    ctx: MemberContext,
    current: CsrfProtectedSession,
    db: DbSession,
) -> None:
    ctx = await lock_writer(db, request, current, ctx)
    await experiments.delete_terminal(db, ctx, experiment_id)
    await check_session(db, request, current)


@router.post(
    "/projects/{project_id}/experiments/estimate", openapi_extra=body_schema(ESTIMATE_BODY)
)
async def estimate_experiment(
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    request: Request,
    current: CsrfProtectedSession,
    _member: MemberPrecheck,
    db: ReadOnlySession,
    settings: SettingsDep,
    run_settings: RunSettingsDep,
) -> EstimateOut:
    body = await read_json(request, ESTIMATE_BODY, limit=criteria.BODY_BYTES)
    ctx = await enter_checked(db, current.user, org_id, Role.MEMBER)
    await check_session(db, request, current)
    quote = await matrix.estimate(
        db, ctx, project_id, body.selection(), settings.environment, run_settings
    )
    await check_session(db, request, current)
    cells = [
        CellEstimateOut(
            provider=p,
            model=m,
            prompt_version_id=v,
            max_calls=c.terms.max_calls,
            max_tokens=c.terms.max_tokens,
            nominal_reserve_usd=c.reserve,
        )
        for (p, m, v), c in quote.cells.items()
    ]
    return EstimateOut(
        rows=quote.rows,
        cell_count=len(cells),
        cells=cells,
        base_calls=quote.rows * len(cells),
        row_authorization_cap=budget.ROW_CAP,
        max_calls=quote.max_calls,
        max_tokens=quote.max_tokens,
        nominal_reserve_usd=quote.reserve,
        price_table_version=next(iter(quote.cells.values())).terms.version,
        warnings=quote.warnings,
        estimated_seconds=quote.seconds,
        fingerprint=quote.fingerprint,
    )
