"""Experiments: launch one cell, read its status and rows, cancel (ADR-0008).

Statuses and row codes are closed sets (Literal), so the generated client types them.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from math import ceil
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field

from benchpress_api.auth import CsrfProtectedSession, CurrentSessionDep, RunSettingsDep, SettingsDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.models import Result
from benchpress_api.org_access import MemberContext
from benchpress_api.repositories import experiments as repo
from benchpress_api.routers.budget import check_session, lock_writer
from benchpress_api.services import experiment_history as history
from benchpress_api.services import experiments, models_catalog
from benchpress_api.services.experiments import ExperimentView, LaunchRequest
from benchpress_api.services.pricing import Prices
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


class ExperimentIn(BaseModel):
    id: uuid.UUID = Field(
        description="Chosen by the client (a random UUID), once per launch: sending the "
        "same launch again with it is safe and answers 200 with the experiment; a "
        "different launch with it is 409 conflict."
    )
    name: DisplayName
    dataset_id: uuid.UUID
    prompt_version_id: uuid.UUID
    provider: str = Field(max_length=100)
    model: str = Field(max_length=200)
    max_output_tokens: int = Field(ge=1, le=2**31 - 1)


class EstimateOut(BaseModel):
    rows: int
    max_calls: int
    max_tokens: int
    nominal_reserve_usd: Decimal
    price_table_version: int
    estimated_seconds: int
    warnings: list[str]


class CellOut(BaseModel):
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
    id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    name: str
    status: ExperimentStatus
    created_by: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None
    cell: CellOut
    total: int = Field(description="Rows the run will have: the dataset's row count.")
    counts: dict[ResultStatus, int] = Field(
        description="Rows by status; rows appear when a worker starts the run."
    )


class ExperimentListAuthor(BaseModel):
    kind: history.AuthorKind
    label: str | None


class ExperimentListCost(BaseModel):
    state: history.CostState
    nominal_usd: Decimal | None
    measured_usd: Decimal | None
    estimated_usd: Decimal | None
    has_unavailable_cost: bool


class ExperimentListItem(BaseModel):
    id: uuid.UUID
    name: str
    status: ExperimentStatus
    created_at: datetime
    dataset_id: uuid.UUID
    dataset_name: str
    author: ExperimentListAuthor
    provider: str
    model: str
    resolved_rows: int
    total_rows: int
    cost: ExperimentListCost


class ExperimentListPage(BaseModel):
    items: list[ExperimentListItem]
    next_cursor: str | None
    prev_cursor: str | None


class ResultOut(BaseModel):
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


class ResultsPage(BaseModel):
    experiment: ExperimentOut
    offset: int
    items: list[ResultOut]


def _out(view: ExperimentView) -> ExperimentOut:
    e, c = view.experiment, view.cell
    return ExperimentOut(
        id=e.id,
        project_id=e.project_id,
        dataset_id=e.dataset_id,
        name=e.name,
        status=cast(ExperimentStatus, e.status),
        created_by=e.created_by,
        created_at=e.created_at,
        finished_at=e.finished_at,
        cell=CellOut(
            id=c.id,
            prompt_version_id=c.prompt_version_id,
            provider=c.provider,
            model=c.model,
            max_output_tokens=c.max_output_tokens,
            status=cast(CellStatus, c.status),
            error_code=cast(CellErrorCode | None, c.error_code),
            finished_at=c.finished_at,
            reserved_usd=c.reserved_usd,
            **(view.finance or {}),
        ),
        total=view.total,
        counts={s: view.counts.get(s, 0) for s in RESULT_STATUSES},
    )


def _result_out(r: Result, view: ExperimentView) -> ResultOut:
    snapshot = view.cell.snapshot or {}
    fake = view.cell.provider == "fake"
    return ResultOut(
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
    for row in rows:
        kind, label = history.author_of(row, ctx.user_id)
        cost = history.cost_of(row)
        items.append(
            ExperimentListItem(
                id=row.id,
                name=row.name,
                status=cast(ExperimentStatus, row.status),
                created_at=row.created_at,
                dataset_id=row.dataset_id,
                dataset_name=row.dataset_name,
                author=ExperimentListAuthor(kind=kind, label=label),
                provider=row.provider,
                model=row.model,
                resolved_rows=row.resolved_rows,
                total_rows=row.total_rows,
                cost=ExperimentListCost(
                    state=cost.state,
                    nominal_usd=cost.nominal_usd,
                    measured_usd=cost.measured_usd,
                    estimated_usd=cost.estimated_usd,
                    has_unavailable_cost=cost.has_unavailable_cost,
                ),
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
    responses={200: {"model": ExperimentOut, "description": "A repeat of the same launch."}},
)
async def create_experiment(
    project_id: uuid.UUID,
    body: ExperimentIn,
    response: Response,
    request: Request,
    ctx: MemberContext,
    current: CsrfProtectedSession,
    db: DbSession,
    settings: SettingsDep,
    run_settings: RunSettingsDep,
) -> ExperimentOut:
    """Create an experiment with one cell and queue it. Members launch."""
    spec = LaunchRequest(
        experiment_id=body.id,
        name=body.name,
        dataset_id=body.dataset_id,
        prompt_version_id=body.prompt_version_id,
        provider=body.provider,
        model=body.model,
        max_output_tokens=body.max_output_tokens,
    )
    quote = None
    if (
        body.provider == "groq"
        and not await repo.get(db, ctx, body.id)
        and not await experiments.was_reserved(db, ctx, body.id)
    ):
        quote = await experiments.estimate(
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
    return _out(await experiments.get(db, ctx, experiment_id))


@router.get("/experiments/{experiment_id}/results")
async def list_experiment_results(
    experiment_id: uuid.UUID,
    ctx: MemberContext,
    db: DbSession,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ResultsPage:
    """Rows in dataset order. The experiment comes along, so one poll shows both."""
    view, page = await experiments.results_page(db, ctx, experiment_id, offset=offset, limit=limit)
    return ResultsPage(
        experiment=_out(view), offset=offset, items=[_result_out(r, view) for r in page]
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
    view = await experiments.cancel(db, ctx, experiment_id, now=utc_now())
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


class EstimateIn(BaseModel):
    dataset_id: uuid.UUID
    prompt_version_id: uuid.UUID
    provider: str = Field(max_length=100)
    model: str = Field(max_length=200)
    max_output_tokens: int = Field(ge=1, le=2**31 - 1)


@router.post("/projects/{project_id}/experiments/estimate")
async def estimate_experiment(
    project_id: uuid.UUID,
    body: EstimateIn,
    ctx: MemberContext,
    _csrf: CsrfProtectedSession,
    db: DbSession,
    settings: SettingsDep,
    run_settings: RunSettingsDep,
) -> EstimateOut:
    quote = await experiments.estimate(
        db,
        ctx,
        project_id,
        LaunchRequest(uuid.UUID(int=0), "", **body.model_dump()),
        settings.environment,
        run_settings,
    )
    t = quote.terms
    model = t.model
    assert model.rpm and model.tpm
    warnings = ["tpd_unconfirmed"] if model.tpd is None else []
    if model.tpd is not None and quote.limiter_total > model.tpd:
        warnings.append("estimate_exceeds_tpd")
    if quote.limiter_largest > model.context_window:
        warnings.append("estimate_exceeds_context_window")
    if quote.limiter_largest > model.tpm:
        warnings.append("estimate_exceeds_tpm")
    return EstimateOut(
        rows=quote.count,
        max_calls=t.max_calls,
        max_tokens=t.max_tokens,
        nominal_reserve_usd=quote.reserve,
        price_table_version=t.version,
        warnings=warnings,
        estimated_seconds=max(
            ceil(60 * quote.count / model.rpm), ceil(60 * quote.limiter_total / model.tpm)
        ),
    )
