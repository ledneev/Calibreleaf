"""Read-only independent evidence for the isolated Playwright fixture, without user content."""

import asyncio
import json
import os
import sys
import uuid
from typing import Any

from financial_server import fixture_target, local_network_only
from sqlalchemy import text

from benchpress_api.db import assert_role_subject_to_rls, create_engine
from benchpress_worker.settings import WORKER_ROLE


async def snapshot(org: uuid.UUID, eid: uuid.UUID) -> dict[str, Any]:
    if fixture_target("BENCHPRESS_DATABASE_URL", "benchpress_app") != fixture_target(
        "BENCHPRESS_WORKER_DATABASE_URL", WORKER_ROLE
    ):
        raise RuntimeError("Mismatched fixture")
    sys.addaudithook(local_network_only)
    engine = create_engine(os.environ["BENCHPRESS_WORKER_DATABASE_URL"])
    try:
        await assert_role_subject_to_rls(engine)
        async with engine.begin() as conn:
            await conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            if await conn.scalar(text("select current_user")) != WORKER_ROLE:
                raise RuntimeError("Expected fixture worker")
            await conn.execute(text("select set_config('app.org_id',:org,true)"), {"org": str(org)})
            args = {"org": org, "eid": eid}

            async def rows(sql: str) -> list[list[Any]]:
                return [list(row) for row in await conn.execute(text(sql), args)]

            return {
                "definitions": await rows("""
                    SELECT position,kind FROM experiment_checks
                    WHERE org_id=:org AND experiment_id=:eid ORDER BY position
                """),
                "jobs": await rows("""
                    SELECT c.model,p.version,j.state FROM experiment_cells c
                    JOIN prompt_versions p ON (p.org_id,p.id)=(c.org_id,c.prompt_version_id)
                    JOIN job_queue j ON (j.org_id,j.cell_id)=(c.org_id,c.id)
                    WHERE c.org_id=:org AND c.experiment_id=:eid ORDER BY 1,2
                """),
                "observations": await rows("""
                    SELECT c.id::text, r.status, r.latency_ms
                    FROM results r JOIN experiment_cells c ON (c.org_id,c.id)=(r.org_id,r.cell_id)
                    WHERE r.org_id=:org AND c.experiment_id=:eid ORDER BY c.id,r.item_idx
                """),
                "results": await rows("""
                    SELECT c.model,p.version,r.item_idx,r.status,r.attempts
                    FROM results r JOIN experiment_cells c ON (c.org_id,c.id)=(r.org_id,r.cell_id)
                    JOIN prompt_versions p ON (p.org_id,p.id)=(c.org_id,c.prompt_version_id)
                    WHERE c.org_id=:org AND c.experiment_id=:eid ORDER BY 1,2,3
                """),
                "checks": await rows("""
                    SELECT c.model,p.version,r.item_idx,cr.position,
                           cr.generation,cr.passed,cr.detail_code
                    FROM check_results cr
                    JOIN results r ON (r.org_id,r.id)=(cr.org_id,cr.result_id)
                    JOIN experiment_cells c ON (c.org_id,c.id)=(r.org_id,r.cell_id)
                    JOIN prompt_versions p ON (p.org_id,p.id)=(c.org_id,c.prompt_version_id)
                    WHERE cr.org_id=:org AND cr.experiment_id=:eid AND c.experiment_id=:eid
                    ORDER BY 1,2,3,4
                """),
                "ledger": await rows("""
                    SELECT c.model,p.version,l.kind,l.subtype,r.item_idx,l.generation,l.basis,
                           l.amount_usd::text
                    FROM budget_ledger l
                    JOIN experiment_cells c ON (c.org_id,c.id)=(l.org_id,l.cell_id)
                    JOIN prompt_versions p ON (p.org_id,p.id)=(c.org_id,c.prompt_version_id)
                    LEFT JOIN results r ON (r.org_id,r.id)=(l.org_id,l.result_id)
                    WHERE l.org_id=:org AND l.experiment_id=:eid AND c.experiment_id=:eid
                     AND l.reservation_id=c.reservation_id
                    ORDER BY 1,2,3,5
                """),
            }
    finally:
        await engine.dispose()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(snapshot(uuid.UUID(sys.argv[1]), uuid.UUID(sys.argv[2])))))
