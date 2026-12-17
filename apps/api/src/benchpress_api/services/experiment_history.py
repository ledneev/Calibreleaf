"""Pagination and read-only finance projection for the project's run history."""

import base64
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.errors import NotFound
from benchpress_api.repositories import experiment_history as repo
from benchpress_api.repositories.experiment_history import HistoryRow
from benchpress_api.repositories.experiment_views import CellStats
from benchpress_api.services import datasets, projects
from benchpress_api.services.experiments import TERMINAL
from benchpress_api.tenancy import OrgContext

CostState = Literal["pending", "unknown", "zero", "fake", "measured", "estimated", "mixed"]
AuthorKind = Literal["self", "member", "former_member", "unknown"]


@dataclass(frozen=True, slots=True)
class HistoryCost:
    state: CostState
    nominal_usd: Decimal | None = None
    measured_usd: Decimal | None = None
    estimated_usd: Decimal | None = None
    has_unavailable_cost: bool = False


def cost_of(row: CellStats) -> HistoryCost:
    if row.provider == "fake":
        return HistoryCost("fake", Decimal(0))

    unavailable = bool(
        row.unavailable_rows
        or row.measured_rows > row.measured_actuals
        or (row.released and row.estimated_rows > row.estimated_actuals)
    )
    measured, estimated = row.measured_usd, row.estimated_usd
    if measured is not None and estimated is not None:
        return HistoryCost("mixed", row.nominal_usd, measured, estimated, unavailable)
    if measured is not None:
        return HistoryCost(
            "measured", measured, measured_usd=measured, has_unavailable_cost=unavailable
        )
    if estimated is not None:
        return HistoryCost(
            "estimated", estimated, estimated_usd=estimated, has_unavailable_cost=unavailable
        )
    if unavailable:
        return HistoryCost("unknown", has_unavailable_cost=True)
    if row.status not in TERMINAL:
        return HistoryCost("pending")
    # A release alone does not establish zero spend. All materialized rows must be resolved
    # with a confirmed zero or never dispatched; queued Stop can close without any rows.
    if (
        row.released
        and row.resolved_rows == row.result_rows
        and (row.result_rows or row.status == "cancelled")
        and not row.measured_rows
        and not row.estimated_rows
    ):
        return HistoryCost("zero", Decimal(0))
    return HistoryCost("unknown", has_unavailable_cost=True)


def combined_cost(cells: list[CellStats]) -> HistoryCost:
    """Use each reservation's own closure as evidence of zero or missing actuals."""
    costs = [cost_of(row) for row in cells]
    if len(costs) == 1:
        return costs[0]
    unavailable = any(c.has_unavailable_cost for c in costs)
    measured = [c.measured_usd for c in costs if c.measured_usd is not None]
    estimated = [c.estimated_usd for c in costs if c.estimated_usd is not None]
    if measured or estimated:
        state: CostState = (
            "mixed" if measured and estimated else "measured" if measured else "estimated"
        )
        return HistoryCost(
            state,
            sum(measured + estimated, Decimal(0)),
            sum(measured, Decimal(0)) if measured else None,
            sum(estimated, Decimal(0)) if estimated else None,
            unavailable,
        )
    if unavailable:
        return HistoryCost("unknown", has_unavailable_cost=True)
    if any(c.state == "pending" for c in costs):
        return HistoryCost("pending")
    if all(c.state == "fake" for c in costs):
        return HistoryCost("fake", Decimal(0))
    return HistoryCost("zero", Decimal(0))


def author_of(row: HistoryRow, user_id: uuid.UUID) -> tuple[AuthorKind, str | None]:
    if row.created_by is None:
        return "unknown", None
    if row.created_by == user_id:
        return "self", None
    if row.author_email is None:
        return "former_member", None
    return "member", row.author_email


def cursor_scope(
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    status: str | None,
    dataset_id: uuid.UUID | None,
    search: str | None,
) -> str:
    fields = json.dumps([str(org_id), str(project_id), status, str(dataset_id), search])
    return hashlib.sha256(fields.encode()).hexdigest()


def encode_cursor(created_at: datetime, experiment_id: uuid.UUID, scope: str) -> str:
    payload = json.dumps([created_at.isoformat(), str(experiment_id), scope], separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(token: str, scope: str) -> tuple[datetime, uuid.UUID]:
    try:
        parts = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if not isinstance(parts, list):
            raise ValueError
        values = cast(list[object], parts)
        if len(values) != 3:
            raise ValueError
        date, experiment_id, digest = values
        if not isinstance(date, str) or not isinstance(experiment_id, str) or digest != scope:
            raise ValueError
        position = datetime.fromisoformat(date), uuid.UUID(experiment_id)
        if position[0].tzinfo != UTC or encode_cursor(*position, scope) != token:
            raise ValueError
        return position
    except (ValueError, RecursionError):
        raise ValueError("Invalid history cursor for these filters.") from None


async def list_page(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    *,
    limit: int,
    status: str | None,
    dataset_id: uuid.UUID | None,
    search: str | None,
    cursor: tuple[datetime, uuid.UUID] | None,
    before: bool,
) -> list[HistoryRow]:
    await projects.get(db, ctx, project_id)
    if (
        dataset_id is not None
        and (await datasets.get(db, ctx, dataset_id)).project_id != project_id
    ):
        raise NotFound
    return await repo.list_page(
        db,
        ctx,
        project_id,
        limit=limit,
        status=status,
        dataset_id=dataset_id,
        search=search,
        cursor=cursor,
        before=before,
    )
