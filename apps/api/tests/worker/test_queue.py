import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api.models import Job
from benchpress_api.run_settings import RunSettings
from benchpress_worker.queue import (
    _claim_for_org,  # pyright: ignore[reportPrivateUsage]
    _heartbeat,  # pyright: ignore[reportPrivateUsage]
    _lock_org,  # pyright: ignore[reportPrivateUsage]
    claim,
    heartbeat,
)

from worker_support import lease, set_lease, take, wait_for_blocker
from world import Run, World, seed_run

pytestmark = pytest.mark.anyio


@pytest.fixture
async def second_job(
    run_a: Run, world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> Run:
    return await seed_run(app_sessions, run_a.org_id, world.alice)


@pytest.mark.parametrize("two_jobs", [False, True])
async def test_competing_claims_serialize_and_respect_the_last_slot(
    worker_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    world: World,
    app_sessions: async_sessionmaker[AsyncSession],
    two_jobs: bool,
) -> None:
    if two_jobs:
        await seed_run(app_sessions, world.org_a, world.alice)
    async with worker_engine.connect() as observer, worker_engine.connect() as first:
        async with first.begin():
            winner = await _claim_for_org(first, run_a.org_id, run_settings)
            assert winner is not None and winner.id == run_a.job
            async with asyncio.TaskGroup() as tasks:
                contender = tasks.create_task(claim(worker_engine, run_settings))
                await wait_for_blocker(observer, first)
                await first.commit()
            assert contender.result() is None
        states = (await observer.scalars(select(Job.state).order_by(Job.created_at))).all()
        assert states == (["running", "queued"] if two_jobs else ["running"])


async def test_claim_skips_a_locked_row_and_claims_a_free_one(
    worker_engine: AsyncEngine, run_settings: RunSettings, run_a: Run, second_job: Run
) -> None:
    async with worker_engine.begin() as holder:
        await holder.execute(select(Job.id).where(Job.id == run_a.job).with_for_update())
        async with asyncio.timeout(5):
            job = await claim(worker_engine, run_settings)
        assert job is not None and job.id == second_job.job


@pytest.mark.parametrize("block_on", ["advisory", "row"])
async def test_heartbeat_cannot_extend_a_lease_that_expired_while_waiting(
    worker_engine: AsyncEngine, run_settings: RunSettings, run_a: Run, block_on: str
) -> None:
    execution = await take(worker_engine, run_settings)
    async with worker_engine.begin() as setup:
        until = await set_lease(setup, run_a, 2)
    async with (
        worker_engine.connect() as observer,
        worker_engine.connect() as holder,
        holder.begin(),
    ):
        if block_on == "advisory":
            await _lock_org(holder, run_a.org_id)
        else:
            await holder.execute(select(Job.id).where(Job.id == run_a.job).with_for_update())
        async with asyncio.TaskGroup() as tasks:
            waiting = tasks.create_task(heartbeat(worker_engine, execution.job, run_settings))
            await wait_for_blocker(observer, holder, until=until)
            await holder.commit()
        assert waiting.result() is False
    assert await lease(worker_engine, run_a) == until


async def test_claim_after_wait_uses_fresh_time_for_due_and_lease(
    worker_engine: AsyncEngine, run_settings: RunSettings, run_a: Run
) -> None:
    execution = await take(worker_engine, run_settings)
    async with worker_engine.begin() as setup:
        until = await set_lease(setup, run_a, 2)
    async with (
        worker_engine.connect() as observer,
        worker_engine.connect() as holder,
        holder.begin(),
    ):
        await _lock_org(holder, run_a.org_id)
        async with worker_engine.connect() as contender:
            async with contender.begin(), asyncio.TaskGroup() as tasks:
                waiting = tasks.create_task(_claim_for_org(contender, run_a.org_id, run_settings))
                await wait_for_blocker(observer, holder, until=until)
                await holder.commit()
            job = waiting.result()
    assert job is not None and (job.id, job.token, job.attempts) == (
        run_a.job,
        execution.job.token + 1,
        1,
    )
    new_lease = await lease(worker_engine, run_a)
    assert (
        new_lease is not None
        and (new_lease - until).total_seconds() >= run_settings.job_lease_seconds
    )


async def test_uncommitted_heartbeat_holds_the_quota_past_the_old_expiry(
    worker_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    second_job: Run,
) -> None:
    execution = await take(worker_engine, run_settings)
    async with worker_engine.begin() as setup:
        until = await set_lease(setup, run_a, 2)
    async with worker_engine.connect() as observer, worker_engine.connect() as holder:
        async with holder.begin():
            # Hold heartbeat's write and advisory lock open across the old expiry.
            assert await _heartbeat(holder, execution.job, run_settings)
            async with worker_engine.connect() as contender:
                async with contender.begin(), asyncio.TaskGroup() as tasks:
                    waiting = tasks.create_task(
                        _claim_for_org(contender, run_a.org_id, run_settings)
                    )
                    await wait_for_blocker(observer, holder, until=until)
                    await holder.commit()
                assert waiting.result() is None
        assert await observer.scalar(select(Job.state).where(Job.id == second_job.job)) == "queued"


async def test_fairness_prefers_an_org_with_fewer_running_jobs(
    worker_engine: AsyncEngine,
    run_a: Run,
    second_job: Run,
    world: World,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    settings = RunSettings(max_running_per_org=2)
    assert (await take(worker_engine, settings)).job.id == run_a.job
    other_org = await seed_run(app_sessions, world.org_b, world.bob)
    assert (await take(worker_engine, settings)).job.id == other_org.job
    assert (await take(worker_engine, settings)).job.id == second_job.job
