import asyncio
import os
import sys

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from benchpress_api.models import Job
from benchpress_api.run_settings import RunSettings
from benchpress_worker.execution import AuthorizedCall, Execution, LeaseLost
from benchpress_worker.fake import Answer, Call
from benchpress_worker.queue import heartbeat
from benchpress_worker.runner import execute

from worker_support import result_rows, set_lease, states, take, wait_until
from world import Run

pytestmark = pytest.mark.anyio


async def counters(engine: AsyncEngine, run: Run) -> tuple[str, int, int]:
    async with engine.connect() as conn:
        return (
            (
                await conn.execute(
                    select(Job.state, Job.claim_token, Job.attempts).where(Job.id == run.job)
                )
            )
            .one()
            .tuple()
        )


@pytest.mark.parametrize("rollback", [False, True])
async def test_shutdown_deadline_changes_row_and_job_together(
    worker_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    monkeypatch: pytest.MonkeyPatch,
    rollback: bool,
) -> None:
    settings = run_settings.model_copy(update={"worker_shutdown_grace_seconds": 0.02})
    old = await take(worker_engine, settings)
    stop = asyncio.Event()
    invoked: list[object] = []

    async def hang(call: Call) -> Answer:
        invoked.append(call.item["q"])
        stop.set()
        await asyncio.Event().wait()
        pytest.fail("the deadline must cancel the pending call")

    class FailedShutdown(Exception):
        pass

    if rollback:

        async def fail_after_row_update(
            conn: AsyncConnection, state: str, **_values: object
        ) -> None:
            assert state == "queued"
            raise FailedShutdown

        monkeypatch.setattr(old, "_set_job", fail_after_row_update)
        with pytest.raises(ExceptionGroup) as error:
            await execute(old, stop, hang)
        assert error.value.subgroup(FailedShutdown) is not None
        assert await counters(worker_engine, run_a) == ("running", 1, 0)
        assert (await result_rows(worker_engine, run_a))[0] == (0, "running", 1, None)
        async with worker_engine.begin() as conn:
            await set_lease(conn, run_a, -1)
    else:
        await execute(old, stop, hang)
        assert await counters(worker_engine, run_a) == ("queued", 1, 0)
        assert (await result_rows(worker_engine, run_a))[0] == (0, "unknown", 1, None)

    new = await take(worker_engine, settings)

    async def count_call(call: Call) -> Answer:
        invoked.append(call.item["q"])
        return await new.fake(call)

    assert new.job.token == 2 and new.job.attempts == int(rollback)
    await execute(new, asyncio.Event(), count_call)
    assert invoked == ["q0", "q1", "q2"]
    assert await states(worker_engine, run_a) == (
        "completed_with_errors",
        "completed_with_errors",
        "done",
        None,
    )
    assert [row[1:3] for row in await result_rows(worker_engine, run_a)] == [
        ("unknown", 1),
        ("succeeded", 1),
        ("succeeded", 1),
    ]


async def test_repeated_graceful_returns_do_not_use_poison_attempts(
    worker_engine: AsyncEngine, run_settings: RunSettings, run_a: Run
) -> None:
    restarts = run_settings.job_poison_after_lease_expiries + 3
    for token in range(1, restarts + 1):
        execution = await take(worker_engine, run_settings)
        assert execution.job.token == token
        await execution.requeue()
        assert await counters(worker_engine, run_a) == ("queued", token, 0)
    execution = await take(worker_engine, run_settings)
    await execute(execution, asyncio.Event(), execution.fake)
    assert await counters(worker_engine, run_a) == ("done", restarts + 1, 0)
    assert await states(worker_engine, run_a) == ("completed", "completed", "done", None)


async def test_takeover_fences_late_writes_while_the_new_lease_is_live(
    worker_engine: AsyncEngine, run_settings: RunSettings, run_a: Run
) -> None:
    old = await take(worker_engine, run_settings)
    assert await old.initialize()
    allowed = await old.next_call()
    assert allowed is not None
    async with worker_engine.begin() as conn:
        await set_lease(conn, run_a, -1)
    new = await take(worker_engine, run_settings)
    assert new.job.takeover and await counters(worker_engine, run_a) == ("running", 2, 1)
    # The new owner has not touched the old running row yet. Only the token can fence it.
    with pytest.raises(LeaseLost):
        await old.record(allowed, await old.fake(allowed.input), 1)
    assert not await heartbeat(worker_engine, old.job, run_settings)
    assert (await result_rows(worker_engine, run_a))[0] == (0, "running", 1, None)
    await execute(new, asyncio.Event(), new.fake)
    assert (await result_rows(worker_engine, run_a))[0] == (0, "unknown", 1, None)


async def test_expired_owners_cannot_write_after_takeover_and_poison_stops_attempts(
    worker_engine: AsyncEngine, run_settings: RunSettings, run_a: Run
) -> None:
    calls: list[AuthorizedCall] = []
    owners: list[Execution] = []
    for token in (1, 2):
        execution = await take(worker_engine, run_settings)
        assert (execution.job.token, execution.job.attempts) == (token, token - 1)
        assert await execution.initialize()
        allowed = await execution.next_call()
        assert allowed is not None and allowed.input.item["q"] == f"q{token - 1}"
        calls.append(allowed)
        owners.append(execution)
        async with worker_engine.begin() as conn:
            await set_lease(conn, run_a, -1)

    poison = await take(worker_engine, run_settings)
    assert not await poison.initialize()
    assert await counters(worker_engine, run_a) == ("failed", 3, 2)
    assert await states(worker_engine, run_a) == (
        "failed",
        "failed",
        "failed",
        "job_attempts_exhausted",
    )
    for owner, allowed in zip(owners, calls, strict=True):
        assert not await heartbeat(worker_engine, owner.job, run_settings)
        with pytest.raises(LeaseLost):
            await owner.record(allowed, await owner.fake(allowed.input), 1)
    assert [row[1:3] for row in await result_rows(worker_engine, run_a)] == [
        ("unknown", 1),
        ("unknown", 1),
        ("not_run", 0),
    ]


async def test_fake_call_timeout_persists_unknown_and_continues(
    worker_engine: AsyncEngine, run_settings: RunSettings, run_a: Run
) -> None:
    execution = await take(
        worker_engine, run_settings.model_copy(update={"fake_call_timeout_seconds": 0.02})
    )

    async def first_times_out(call: Call) -> Answer:
        if call.item["q"] == "q0":
            await asyncio.Event().wait()
        return await execution.fake(call)

    await execute(execution, asyncio.Event(), first_times_out)
    assert await counters(worker_engine, run_a) == ("done", 1, 0)
    assert [row[1:3] for row in await result_rows(worker_engine, run_a)] == [
        ("unknown", 1),
        ("succeeded", 1),
        ("succeeded", 1),
    ]


async def test_killing_a_real_worker_preserves_progress_on_takeover(
    worker_database_url: str, worker_engine: AsyncEngine, run_a: Run
) -> None:
    settings = RunSettings(job_lease_seconds=3, job_heartbeat_seconds=1)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "benchpress_worker.main",
        env={
            **os.environ,
            "BENCHPRESS_ENVIRONMENT": "dev",
            "BENCHPRESS_WORKER_DATABASE_URL": worker_database_url,
            "BENCHPRESS_RUN_FAKE_DELAY_SECONDS": "30",
            "BENCHPRESS_RUN_JOB_LEASE_SECONDS": "3",
            "BENCHPRESS_RUN_JOB_HEARTBEAT_SECONDS": "1",
        },
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(15):
            while True:
                assert process.returncode is None
                if (await result_rows(worker_engine, run_a))[:1] == [(0, "running", 1, None)]:
                    break
                await asyncio.sleep(0.05)
    finally:
        if process.returncode is None:
            process.kill()
        await asyncio.wait_for(process.wait(), timeout=5)
    assert await counters(worker_engine, run_a) == ("running", 1, 0)
    async with worker_engine.connect() as conn, asyncio.timeout(10):
        until = await conn.scalar(select(Job.lease_until).where(Job.id == run_a.job))
        assert until is not None
        await wait_until(conn, until)
    execution = await take(worker_engine, settings)
    assert (execution.job.token, execution.job.attempts) == (2, 1)
    await execute(execution, asyncio.Event(), execution.fake)
    assert [row[1:3] for row in await result_rows(worker_engine, run_a)] == [
        ("unknown", 1),
        ("succeeded", 1),
        ("succeeded", 1),
    ]
