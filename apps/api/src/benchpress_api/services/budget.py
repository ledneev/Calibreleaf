"""Price snapshots, estimates and the organization ledger."""

import uuid
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.errors import BudgetInsufficient, Conflict, RunCapExceeded
from benchpress_api.models import BudgetEntry, BudgetPool
from benchpress_api.repositories import datasets
from benchpress_api.services.pricing import ModelPrice
from benchpress_api.services.prompt_template import PromptSize
from benchpress_api.tenancy import OrgContext

ROW_CAP = 9


class ReservationTerms(BaseModel):
    version: int
    model: ModelPrice
    max_output: int
    overhead: int
    limiter_overhead: int
    output_bytes: int
    input_bytes: int
    max_calls: int
    max_tokens: int = 0

    def limiter_tokens(self, estimated_input: int) -> int:
        return (estimated_input - self.overhead + 3) // 4 + self.limiter_overhead + self.max_output


def row_estimate(
    terms: ReservationTerms, layout: PromptSize, data: Mapping[str, Any]
) -> tuple[int, Decimal]:
    size = layout.rendered_bytes(data)
    tokens = size + terms.overhead
    if size > terms.input_bytes or tokens > 2**31 - 1:
        raise RunCapExceeded
    price = terms.model.prices.upper_cost(tokens, terms.max_output)
    assert price is not None
    return tokens, price


async def estimate_rows(
    db: AsyncSession,
    ctx: OrgContext,
    dataset_id: uuid.UUID,
    count: int,
    system: str,
    template: str,
    terms: ReservationTerms,
) -> tuple[Decimal, int, int]:
    if count > terms.max_calls:
        raise RunCapExceeded
    total = Decimal(0)
    largest = 0
    limiter_total = 0
    limiter_largest = 0
    layout = PromptSize.compile(system, template)
    for offset in range(0, count, 64):
        rows = await datasets.list_items(db, ctx, dataset_id, offset=offset, limit=64)
        if len(rows) != min(64, count - offset):
            raise Conflict
        for row in rows:
            tokens, price = row_estimate(terms, layout, row)
            largest = max(largest, tokens + terms.max_output)
            total += price
            limiter = terms.limiter_tokens(tokens)
            limiter_total += limiter
            limiter_largest = max(limiter_largest, limiter)
    terms.max_calls = min(count * ROW_CAP, terms.max_calls)
    terms.max_tokens = terms.max_calls * largest
    return total, limiter_total, limiter_largest


class Summary(BaseModel):
    pool_total_usd: Decimal
    available_usd: Decimal
    open_reserved_usd: Decimal
    measured_actual_usd: Decimal
    estimated_actual_usd: Decimal
    pending_estimated_usd: Decimal
    unknown_count: int
    failed_estimated_count: int
    pool_revision: int


async def summary(db: AsyncSession, org: uuid.UUID) -> Summary:
    row = (
        (
            await db.execute(
                text("""
        WITH events AS (SELECT * FROM budget_ledger WHERE org_id=:org),
        pool AS (SELECT amount_usd,pool_revision FROM events WHERE kind='pool_set'
                 ORDER BY pool_revision DESC LIMIT 1),
        totals AS (SELECT coalesce(sum(amount_usd) FILTER(WHERE kind='reserve'),0) held,
             coalesce(sum(amount_usd) FILTER(WHERE kind='release'),0) released,
             coalesce(sum(amount_usd) FILTER(WHERE basis='estimated'),0) estimated,
             coalesce(sum(amount_usd) FILTER(WHERE basis='measured'),0) measured,
             coalesce(sum(amount_usd) FILTER(WHERE subtype='original' AND NOT EXISTS
                  (SELECT FROM events l WHERE l.reservation_id=e.id AND l.kind='release')),0) open
             FROM events e)
        SELECT coalesce(pool.amount_usd,0) pool_total_usd, coalesce(pool.pool_revision,0)
            pool_revision,
            coalesce(pool.amount_usd,0)-held+released available_usd, open open_reserved_usd,
            measured measured_actual_usd, estimated estimated_actual_usd,
            (SELECT count(*) FROM events WHERE result_status='unknown')+
              (SELECT count(*) FROM results r WHERE r.org_id=:org AND r.status='unknown'
               AND r.cost_basis='estimated' AND NOT EXISTS(SELECT FROM events WHERE
                   result_id=r.id)) unknown_count,
            (SELECT count(*) FROM events WHERE result_status='failed' AND basis='estimated')+
              (SELECT count(*) FROM results r WHERE r.org_id=:org AND r.status='failed'
               AND r.cost_basis='estimated' AND NOT EXISTS(SELECT FROM events WHERE
                   result_id=r.id)) failed_estimated_count,
            (SELECT coalesce(sum(cost_usd),0) FROM results r WHERE r.org_id=:org AND
                r.cost_basis='estimated'
                AND NOT EXISTS (SELECT FROM events WHERE result_id=r.id AND kind='actual'))
                    pending_estimated_usd
        FROM totals LEFT JOIN pool ON true
    """),
                {"org": org},
            )
        )
        .mappings()
        .one()
    )
    return Summary.model_validate(row)


async def lock_pool(db: AsyncSession, org: uuid.UUID, *, create: bool = False) -> bool:
    if create:
        await db.execute(
            text("INSERT INTO budget_pools(org_id) VALUES (:org) ON CONFLICT DO NOTHING"),
            {"org": org},
        )
    return (
        await db.scalar(select(BudgetPool.org_id).where(BudgetPool.org_id == org).with_for_update())
        is not None
    )


async def set_pool(
    db: AsyncSession, ctx: OrgContext, operation: uuid.UUID, amount: Decimal
) -> tuple[int, Summary]:
    existing = (
        await db.execute(
            select(
                BudgetEntry.actor_user_id, BudgetEntry.amount_usd, BudgetEntry.pool_revision
            ).where(BudgetEntry.org_id == ctx.org_id, BudgetEntry.pool_operation_id == operation)
        )
    ).one_or_none()
    before = await summary(db, ctx.org_id)
    if existing is not None:
        if (existing.actor_user_id, existing.amount_usd) != (ctx.user_id, amount):
            raise Conflict
        return existing.pool_revision, before
    if amount < before.pool_total_usd and amount - before.pool_total_usd + before.available_usd < 0:
        raise BudgetInsufficient
    revision = before.pool_revision + 1
    await db.execute(
        text("""INSERT INTO budget_ledger(org_id,kind,amount_usd,actor_user_id,
            pool_operation_id,pool_revision)
        VALUES(:org,'pool_set',:amount,:actor,:operation,:revision)"""),
        {
            "org": ctx.org_id,
            "amount": amount,
            "actor": ctx.user_id,
            "operation": operation,
            "revision": revision,
        },
    )
    return revision, await summary(db, ctx.org_id)
