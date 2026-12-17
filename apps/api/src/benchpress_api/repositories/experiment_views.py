"""One snapshot of per-cell progress and settlement, shared by history and results."""

import uuid
from dataclasses import dataclass, fields
from decimal import Decimal

from sqlalchemy import Boolean, Integer, Numeric, exists, literal_column, select, text, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from benchpress_api.errors import NotFound
from benchpress_api.models import (
    Dataset,
    Experiment,
    ExperimentCell,
    Membership,
    Prompt,
    PromptVersion,
    Result,
)
from benchpress_api.repositories import checks as check_repo
from benchpress_api.services.checks import Detail, Specs
from benchpress_api.tenancy import OrgContext

RESULT_STATUSES = ("pending", "running", "succeeded", "failed", "unknown", "cancelled", "not_run")


@dataclass(frozen=True, slots=True)
class CellStats:
    status: str
    provider: str
    model: str
    total_rows: int
    resolved_rows: int
    result_rows: int
    unavailable_rows: int
    measured_rows: int
    estimated_rows: int
    measured_actuals: int
    estimated_actuals: int
    nominal_usd: Decimal | None
    measured_usd: Decimal | None
    estimated_usd: Decimal | None
    released: bool
    released_usd: Decimal | None
    overrun_usd: Decimal | None

    @property
    def unstarted(self) -> int:
        return self.total_rows - self.result_rows if self.status == "cancelled" else 0


@dataclass(frozen=True, slots=True)
class Quality:
    planned: int
    evaluated: int
    passed: int
    failed: int
    not_evaluated: int
    evaluator_error_rows: int
    limit_rows: int
    incomplete_rows: int


@dataclass(frozen=True, slots=True)
class Outcome:
    position: int
    passed: bool | None
    detail_code: Detail | None


@dataclass(frozen=True, slots=True)
class Latency:
    observed: int
    p50_ms: int | None


@dataclass(frozen=True, slots=True)
class CellView:
    cell: ExperimentCell
    prompt_name: str
    version: int
    stats: CellStats
    counts: dict[str, int]
    quality: Quality | None
    latency: Latency | None


@dataclass(frozen=True, slots=True)
class ExperimentView:
    experiment: Experiment
    cells: list[CellView]
    selected: CellView
    items: list[Result]
    checks: Specs
    verdicts: dict[uuid.UUID, list[Outcome]]


def stats_sql(*, details: bool, include_latency: bool = False) -> str:
    """The two independent aggregates are correlated to e (experiment) and c (cell)."""
    counts = ""
    if details:
        counts = "".join(f"count(*) FILTER (WHERE status='{s}') AS n_{s}," for s in RESULT_STATUSES)
    # Only paged Results reads need a sort. Keep launch, Stop and History lightweight.
    if include_latency:
        observed = "status='succeeded' AND latency_ms IS NOT NULL AND latency_ms >= 0"
        counts += f"""count(*) FILTER (WHERE {observed}) AS observed,
                      percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms)
                          FILTER (WHERE {observed}) AS p50_ms,"""
    return f"""SELECT r.*, a.* FROM LATERAL (
            SELECT {counts} count(*) AS result_rows,
                   count(*) FILTER (WHERE status IN
                       ('succeeded','failed','unknown','cancelled','not_run')) AS resolved_rows,
                   count(*) FILTER (WHERE cost_basis IS NULL AND (
                       status IN ('succeeded','failed','unknown') OR
                       (status IN ('cancelled','not_run') AND attempts > 0)
                   )) AS unavailable_rows,
                   count(*) FILTER (WHERE cost_basis = 'measured') AS measured_rows,
                   count(*) FILTER (WHERE cost_basis = 'estimated') AS estimated_rows
            FROM results WHERE org_id = c.org_id AND cell_id = c.id AND dataset_id = e.dataset_id
        ) r
        CROSS JOIN LATERAL (
            SELECT count(*) FILTER (WHERE kind = 'actual' AND basis = 'measured')
                       AS measured_actuals,
                   count(*) FILTER (WHERE kind = 'actual' AND basis = 'estimated')
                       AS estimated_actuals,
                   sum(amount_usd) FILTER (WHERE kind = 'actual') AS nominal_usd,
                   sum(amount_usd) FILTER (WHERE kind = 'actual' AND basis = 'measured')
                       AS measured_usd,
                   sum(amount_usd) FILTER (WHERE kind = 'actual' AND basis = 'estimated')
                       AS estimated_usd,
                   sum(amount_usd) FILTER (WHERE kind = 'release') AS released_usd,
                   sum(amount_usd) FILTER (WHERE subtype = 'overrun') AS overrun_usd,
                   count(*) FILTER (WHERE kind = 'release') > 0 AS released
            FROM budget_ledger
            WHERE org_id = c.org_id AND reservation_id = c.reservation_id AND cell_id = c.id
        ) a"""


# Group *before* counting rows. Unavailable outcomes never enter the pass denominator.
# This aggregate is deliberately separate from progress and all financial entries.
_QUALITY = """
    SELECT count(*) FILTER (WHERE n = e.check_count AND known = e.check_count) AS evaluated,
           count(*) FILTER (WHERE n = e.check_count AND known = e.check_count AND passed) AS passed,
           count(*) FILTER (WHERE error) AS evaluator_errors,
           count(*) FILTER (WHERE limited) AS limited,
           count(*) FILTER (WHERE n <> e.check_count) AS incomplete
    FROM (
        SELECT count(cr.position) AS n, count(cr.passed) AS known,
               bool_and(cr.passed IS TRUE) AS passed,
               bool_or(cr.detail_code = 'evaluator_error') AS error,
               bool_or(cr.detail_code = 'evaluation_limit') AS limited
        FROM results r
        LEFT JOIN check_results cr ON cr.org_id=r.org_id AND cr.result_id=r.id
            AND cr.experiment_id=e.id AND cr.generation=r.attempts
        WHERE e.check_count>0 AND r.org_id=c.org_id AND r.cell_id=c.id
            AND r.dataset_id=e.dataset_id AND r.status='succeeded'
        GROUP BY r.id
    ) per_row
"""

# Send the immutable definitions only once per snapshot, even with a large page.
_DEFINITIONS = literal_column(
    """
    CASE WHEN e.check_count>0 AND row_number() OVER ()=1 THEN (
        SELECT jsonb_agg(jsonb_build_array(d.kind,d.expected_column,d.schema_text)
                         ORDER BY d.position)
        FROM experiment_checks d WHERE d.org_id=e.org_id AND d.experiment_id=e.id
    ) END""",
    JSONB(),
).label("definitions")

_OUTCOMES = literal_column(
    """
    CASE WHEN e.check_count>0 AND page.status='succeeded' THEN (
        SELECT jsonb_agg(jsonb_build_array(cr.position,cr.passed,cr.detail_code)
                         ORDER BY cr.position)
        FROM check_results cr WHERE cr.org_id=e.org_id AND cr.experiment_id=e.id
           AND cr.result_id=page.id AND cr.generation=page.attempts
    ) END""",
    JSONB(),
).label("outcomes")


async def read(
    db: AsyncSession,
    ctx: OrgContext,
    experiment_id: uuid.UUID,
    *,
    cell_id: uuid.UUID | None = None,
    offset: int = 0,
    limit: int = 0,
) -> ExperimentView:
    """Read the selected page and every summary without a second snapshot or cross product."""
    e = aliased(Experiment, name="e")
    c = aliased(ExperimentCell, name="c")
    names = [
        f.name
        for f in fields(CellStats)
        if f.name not in {"provider", "model", "status", "total_rows"}
    ]
    include_latency = limit > 0
    stats = (
        text(stats_sql(details=True, include_latency=include_latency))
        .columns(
            **{
                n: Numeric() if n.endswith("_usd") else Boolean() if n == "released" else Integer()
                for n in names
            },
            **{f"n_{s}": Integer() for s in RESULT_STATUSES},
            **({"observed": Integer(), "p50_ms": Integer()} if include_latency else {}),
        )
        .lateral("stats")
    )
    quality = (
        text(_QUALITY)
        .columns(
            evaluated=Integer(),
            passed=Integer(),
            evaluator_errors=Integer(),
            limited=Integer(),
            incomplete=Integer(),
        )
        .lateral("quality")
    )
    selected = (
        cell_id
        if cell_id is not None
        else (
            select(ExperimentCell.id)
            .where(
                ExperimentCell.org_id == ctx.org_id, ExperimentCell.experiment_id == experiment_id
            )
            .order_by(
                ExperimentCell.provider,
                ExperimentCell.model,
                ExperimentCell.prompt_version_id,
                ExperimentCell.id,
            )
            .limit(1)
            .scalar_subquery()
        )
    )
    page = aliased(
        Result,
        select(Result)
        .where(
            Result.org_id == ctx.org_id,
            Result.cell_id == c.id,
            Result.dataset_id == e.dataset_id,
            c.id == selected,
        )
        .order_by(Result.item_idx)
        .limit(limit)
        .offset(offset)
        .correlate(e, c)
        .lateral("page"),
        name="page_result",
    )
    query = (
        select(
            e,
            c,
            Dataset.row_count,
            Prompt.name,
            PromptVersion.version,
            page,
            *stats.c,
            *quality.c,
            _DEFINITIONS,
            _OUTCOMES,
        )
        .select_from(e)
        .join(c, (c.org_id == e.org_id) & (c.experiment_id == e.id))
        .join(
            Dataset,
            (Dataset.org_id == e.org_id)
            & (Dataset.id == e.dataset_id)
            & (Dataset.project_id == e.project_id),
        )
        .join(
            PromptVersion,
            (PromptVersion.org_id == c.org_id) & (PromptVersion.id == c.prompt_version_id),
        )
        .join(
            Prompt,
            (Prompt.org_id == c.org_id)
            & (Prompt.id == PromptVersion.prompt_id)
            & (Prompt.project_id == e.project_id),
        )
        .join(stats, true())
        .join(quality, true())
        .outerjoin(page, true())
        .where(
            e.org_id == ctx.org_id,
            e.id == experiment_id,
            exists().where(Membership.org_id == ctx.org_id, Membership.user_id == ctx.user_id),
        )
        .order_by(c.provider, c.model, c.prompt_version_id, c.id, page.item_idx)
        .execution_options(populate_existing=True)
    )
    cells: dict[uuid.UUID, CellView] = {}
    items: list[Result] = []
    definitions: Specs = ()
    verdicts: dict[uuid.UUID, list[Outcome]] = {}
    experiment: Experiment | None = None
    for data in (await db.execute(query)).mappings():
        experiment = data["e"]
        assert experiment is not None
        if data["definitions"]:
            definitions = tuple(check_repo.from_fields(*spec) for spec in data["definitions"])
        cell: ExperimentCell = data["c"]
        result: Result | None = data["page_result"]
        if cell.id not in cells:
            info = CellStats(
                status=cell.status,
                provider=cell.provider,
                model=cell.model,
                total_rows=data[Dataset.row_count],
                **{n: data[n] for n in names},
            )
            cells[cell.id] = CellView(
                cell,
                data[Prompt.name],
                data[PromptVersion.version],
                info,
                {s: data[f"n_{s}"] for s in RESULT_STATUSES},
                Quality(
                    planned=info.total_rows,
                    evaluated=data["evaluated"],
                    passed=data["passed"],
                    failed=data["evaluated"] - data["passed"],
                    not_evaluated=info.total_rows - data["evaluated"],
                    evaluator_error_rows=data["evaluator_errors"],
                    limit_rows=data["limited"],
                    incomplete_rows=data["incomplete"],
                )
                if experiment.check_count
                else None,
                Latency(data["observed"], data["p50_ms"]) if include_latency else None,
            )
        if result is not None:
            items.append(result)
            records: list[tuple[int, bool | None, Detail | None]] = data["outcomes"] or []
            verdicts[result.id] = [Outcome(*record) for record in records]
    if experiment is None or not cells or (cell_id is not None and cell_id not in cells):
        raise NotFound
    if len(definitions) != experiment.check_count:
        raise RuntimeError("Incomplete check definitions")
    return ExperimentView(
        experiment,
        list(cells.values()),
        cells[cell_id or next(iter(cells))],
        items,
        definitions,
        verdicts,
    )
