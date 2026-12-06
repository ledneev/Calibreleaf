import asyncio
from datetime import datetime

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from benchpress_api.models import Experiment, ExperimentCell, Job, Result
from benchpress_api.run_settings import RunSettings
from benchpress_worker.execution import Execution
from benchpress_worker.fake import Fake
from benchpress_worker.queue import claim, database_time

from world import SET_ORG, Run


async def take(engine: AsyncEngine, settings: RunSettings, *, prod: bool = False) -> Execution:
    job = await claim(engine, settings)
    assert job is not None
    return Execution(engine, job, settings, Fake("prod" if prod else "dev", settings))


async def set_lease(conn: AsyncConnection, run: Run, seconds: float) -> datetime:
    until = (
        await conn.execute(
            update(Job)
            .where(Job.id == run.job)
            .values(lease_until=text("clock_timestamp() + :seconds * interval '1 second'"))
            .returning(Job.lease_until),
            {"seconds": seconds},
        )
    ).scalar_one()
    assert until is not None
    return until


async def wait_for_blocker(
    observer: AsyncConnection, holder: AsyncConnection, *, until: datetime | None = None
) -> None:
    pid = await holder.scalar(text("SELECT pg_backend_pid()"))
    async with asyncio.timeout(5):
        while True:
            await observer.execute(text("SELECT pg_stat_clear_snapshot()"))
            blocked = await observer.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_stat_activity"
                    " WHERE :pid = ANY(pg_blocking_pids(pid)))"
                ),
                {"pid": pid},
            )
            if blocked:
                break
            await asyncio.sleep(0.01)
    if until is not None:
        assert await database_time(observer) < until
        async with asyncio.timeout(5):
            await wait_until(observer, until)


async def wait_until(conn: AsyncConnection, until: datetime) -> None:
    await conn.execute(
        text(
            "SELECT pg_sleep(greatest(0, extract(epoch FROM"
            " CAST(:until AS timestamptz) - clock_timestamp())))"
        ),
        {"until": until},
    )


async def lease(engine: AsyncEngine, run: Run) -> datetime | None:
    async with engine.connect() as conn:
        return await conn.scalar(select(Job.lease_until).where(Job.id == run.job))


async def result_rows(engine: AsyncEngine, run: Run) -> list[tuple[int, str, int, str | None]]:
    async with engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(run.org_id)})
        rows = await conn.execute(
            select(Result.item_idx, Result.status, Result.attempts, Result.output_text)
            .where(Result.org_id == run.org_id, Result.cell_id == run.cell)
            .order_by(Result.item_idx, Result.dataset_id)
        )
        return [row.tuple() for row in rows]


async def states(engine: AsyncEngine, run: Run) -> tuple[str, str, str, str | None]:
    async with engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(run.org_id)})
        return (
            (
                await conn.execute(
                    select(
                        Experiment.status,
                        ExperimentCell.status,
                        Job.state,
                        ExperimentCell.error_code,
                    )
                    .select_from(Experiment)
                    .join(ExperimentCell)
                    .join(Job)
                    .where(Experiment.org_id == run.org_id, Job.id == run.job)
                )
            )
            .one()
            .tuple()
        )
