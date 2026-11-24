"""Experiments: launch one cell, read its status and rows, cancel (ADR-0008).

Statuses and row codes are closed sets (Literal), so the generated client types them.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from benchpress_api.auth import CsrfProtectedSession, CurrentSessionDep, RunSettingsDep, SettingsDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.models import Result
from benchpress_api.org_access import MemberContext
from benchpress_api.services import experiments, models_catalog
from benchpress_api.services.experiments import ExperimentView, LaunchRequest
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
]
ResultErrorCode = Literal["provider_unavailable", "rate_limited", "request_refused_by_provider"]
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


class CellOut(BaseModel):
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


class ResultOut(BaseModel):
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
        ),
        total=view.total,
        counts={s: view.counts.get(s, 0) for s in RESULT_STATUSES},
    )


def _result_out(r: Result) -> ResultOut:
    return ResultOut(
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
        for m in models_catalog.available_models(settings.environment)
    ]


@router.post(
    "/projects/{project_id}/experiments",
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": ExperimentOut, "description": "A repeat of the same launch."}},
)
async def create_experiment(
    project_id: uuid.UUID,
    body: ExperimentIn,
    response: Response,
    ctx: MemberContext,
    _csrf: CsrfProtectedSession,
    db: DbSession,
    settings: SettingsDep,
    run_settings: RunSettingsDep,
) -> ExperimentOut:
    """Create an experiment with one cell and queue it. Members launch."""
    launched = await experiments.launch(
        db,
        ctx,
        project_id,
        LaunchRequest(
            experiment_id=body.id,
            name=body.name,
            dataset_id=body.dataset_id,
            prompt_version_id=body.prompt_version_id,
            provider=body.provider,
            model=body.model,
            max_output_tokens=body.max_output_tokens,
        ),
        environment=settings.environment,
        run_settings=run_settings,
        now=utc_now(),
    )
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
    return ResultsPage(experiment=_out(view), offset=offset, items=[_result_out(r) for r in page])


@router.post("/experiments/{experiment_id}/cancel")
async def cancel_experiment(
    experiment_id: uuid.UUID, ctx: MemberContext, _csrf: CsrfProtectedSession, db: DbSession
) -> ExperimentOut:
    """The author or an admin/owner. Safe to repeat: a finished experiment stays as it is."""
    return _out(await experiments.cancel(db, ctx, experiment_id, now=utc_now()))
