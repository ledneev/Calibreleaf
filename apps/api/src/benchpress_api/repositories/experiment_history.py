"""Read one project history page and its aggregates in one PostgreSQL snapshot."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.errors import NotFound
from benchpress_api.repositories.experiment_views import CellStats, stats_sql
from benchpress_api.tenancy import OrgContext


@dataclass(frozen=True, slots=True)
class HistoryRow(CellStats):
    id: uuid.UUID
    name: str
    created_at: datetime
    dataset_id: uuid.UUID
    dataset_name: str
    created_by: uuid.UUID | None
    author_email: str | None
    prompt_version_id: uuid.UUID
    experiment_status: str
    reserved_usd: Decimal | None
    has_more: bool
    has_opposite: bool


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
    filters = ["e.org_id = :org", "e.project_id = :project"]
    params: dict[str, object] = {
        "org": ctx.org_id,
        "project": project_id,
        "user": ctx.user_id,
        "lookahead": limit + 1,
        "limit": limit,
    }
    if status is not None:
        filters.append("e.status = :status")
        params["status"] = status
    if dataset_id is not None:
        filters.append("e.dataset_id = :dataset")
        params["dataset"] = dataset_id
    if search is not None:
        filters.append("e.name ILIKE :pattern ESCAPE '!'")
        escaped = search.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        params["pattern"] = f"%{escaped}%"

    # Only fixed SQL fragments are interpolated. The page and the reverse probe share filters.
    scope = " AND ".join(filters)
    direction, seek, opposite = ("ASC", ">", "<") if before else ("DESC", "<", ">")
    boundary = ""
    has_opposite = "false"
    if cursor is not None:
        params["date"], params["id"] = cursor
        boundary = f"AND (e.created_at, e.id) {seek} (:date, :id)"
        has_opposite = f"""EXISTS (
            SELECT FROM experiments e WHERE {scope} AND (e.created_at, e.id) {opposite}
            (SELECT created_at, id FROM page
             ORDER BY created_at {direction}, id {direction} LIMIT 1)
        )"""

    rows = await db.execute(
        text(f"""
        WITH viewer AS MATERIALIZED (
            SELECT EXISTS (
                SELECT FROM memberships WHERE org_id = :org AND user_id = :user
            ) AS can_read
        ), candidates AS MATERIALIZED (
            SELECT e.id, e.org_id, e.project_id, e.dataset_id, e.name, e.status,
                   e.created_at, e.created_by
            FROM experiments e
            WHERE (SELECT can_read FROM viewer) AND {scope} {boundary}
            ORDER BY e.created_at {direction}, e.id {direction}
            LIMIT :lookahead
        ), page AS MATERIALIZED (
            SELECT * FROM candidates ORDER BY created_at {direction}, id {direction} LIMIT :limit
        ), entries AS (
        SELECT e.id, e.name, e.status AS experiment_status, e.created_at,
               e.dataset_id, d.name AS dataset_name, e.created_by, u.email AS author_email,
               c.provider, c.model, c.prompt_version_id, c.status, c.reserved_usd,
               d.row_count AS total_rows, stats.*,
               (SELECT count(*) > :limit FROM candidates) AS has_more,
               ({has_opposite}) AS has_opposite
        FROM page e
        JOIN datasets d ON (d.org_id, d.project_id, d.id) = (e.org_id, e.project_id, e.dataset_id)
        JOIN experiment_cells c ON (c.org_id, c.experiment_id) = (e.org_id, e.id)
        LEFT JOIN memberships m ON (m.org_id, m.user_id) = (e.org_id, e.created_by)
        LEFT JOIN users u ON u.id = m.user_id AND m.user_id <> :user
        CROSS JOIN LATERAL ({stats_sql(details=False)}) stats
        )
        SELECT viewer.can_read, entries.*
        FROM viewer LEFT JOIN entries ON viewer.can_read
        ORDER BY entries.created_at DESC, entries.id DESC
        """),
        params,
    )
    page: list[HistoryRow] = []
    for row in rows.mappings():
        fields = dict(row)
        if not fields.pop("can_read"):
            raise NotFound
        if fields["id"] is not None:
            page.append(HistoryRow(**fields))
    return page
