"""Append actuals and close on the caller's fenced transaction."""

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from benchpress_worker.queue import Claim

_ACTUAL = """
INSERT INTO budget_ledger(org_id,kind,reservation_id,experiment_id,cell_id,result_id,
    generation,result_status,amount_usd,basis,input_tokens,output_tokens,cached_input_tokens,reasoning_tokens)
SELECT c.org_id,'actual',c.reservation_id,c.experiment_id,c.id,r.id,r.attempts,r.status,
    r.cost_usd,r.cost_basis,
    CASE WHEN r.cost_basis='estimated' THEN r.estimated_input_tokens ELSE r.input_tokens END,
    CASE WHEN r.cost_basis='estimated' THEN c.max_output_tokens ELSE r.output_tokens END,
    r.cached_input_tokens,r.reasoning_tokens
FROM results r JOIN experiment_cells c ON (c.org_id,c.id)=(r.org_id,r.cell_id)
WHERE c.org_id=:org AND c.id=:cell AND r.cost_basis IN ('measured','estimated')
"""


async def measured(conn: AsyncConnection, job: Claim, result: uuid.UUID) -> None:
    await conn.execute(
        text(_ACTUAL + " AND r.id=:result"),
        {"org": job.org_id, "cell": job.cell_id, "result": result},
    )


async def close(conn: AsyncConnection, job: Claim, reservation: uuid.UUID) -> None:
    args = {"org": job.org_id, "cell": job.cell_id, "res": reservation}
    await conn.execute(
        text(
            _ACTUAL
            + """ AND r.cost_basis='estimated' AND NOT EXISTS (
        SELECT FROM budget_ledger a WHERE a.org_id=r.org_id AND
            a.reservation_id=c.reservation_id AND a.result_id=r.id)"""
        ),
        args,
    )
    totals = (
        await conn.execute(
            text("""SELECT
        sum(amount_usd) FILTER(WHERE subtype='original') reserve,
        coalesce(sum(amount_usd) FILTER(WHERE kind='actual'),0) actual
        FROM budget_ledger WHERE org_id=:org AND reservation_id=:res AND cell_id=:cell"""),
            args,
        )
    ).one()
    adjustment = max(0, totals.actual - totals.reserve)
    release = totals.reserve + adjustment - totals.actual
    append = text("""INSERT INTO budget_ledger(org_id,kind,subtype,reservation_id,
        experiment_id,cell_id,amount_usd)
        SELECT org_id,:kind,:subtype,id,experiment_id,cell_id,:amount FROM budget_ledger
        WHERE org_id=:org AND cell_id=:cell AND id=:res AND subtype='original'""")
    if adjustment:
        await conn.execute(
            append, {**args, "kind": "reserve", "subtype": "overrun", "amount": adjustment}
        )
    await conn.execute(append, {**args, "kind": "release", "subtype": None, "amount": release})
