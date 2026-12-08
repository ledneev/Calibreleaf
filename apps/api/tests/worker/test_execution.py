import asyncio
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime

import pytest
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.db import create_engine
from benchpress_api.errors import Forbidden
from benchpress_api.models import Experiment, Job, Project, Result
from benchpress_api.run_settings import RunSettings
from benchpress_api.services.experiments import cancel
from benchpress_api.tenancy import OrgContext, Role
from benchpress_worker.execution import LeaseLost, Target
from benchpress_worker.fake import Answer, Call
from benchpress_worker.queue import claim
from benchpress_worker.runner import execute

from worker_support import result_rows, set_lease, states, take, wait_for_blocker, wait_until
from world import SET_ORG, Run, World, seed_run

pytestmark = pytest.mark.anyio
Sessions = async_sessionmaker[AsyncSession]


async def stop(sessions: Sessions, run: Run, author: uuid.UUID, role: Role = Role.OWNER) -> str:
    async with sessions.begin() as session:
        await session.execute(SET_ORG, {"v": str(run.org_id)})
        view = await cancel(
            session, OrgContext(run.org_id, author, role), run.experiment, now=utc_now()
        )
        return view.experiment.status


async def test_success_uses_only_the_experiment_dataset(
    worker_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    world: World,
    app_sessions: Sessions,
) -> None:
    other_dataset = await seed_run(app_sessions, world.org_a, world.alice, items=5)
    other_org = await seed_run(app_sessions, world.org_b, world.bob)
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(run_a.org_id)})
        # A same-org result can satisfy the FKs with the wrong dataset.
        await conn.execute(
            insert(Result).values(
                org_id=run_a.org_id,
                cell_id=run_a.cell,
                dataset_id=other_dataset.dataset,
                item_idx=4,
                status="pending",
            )
        )
    execution = await take(worker_engine, run_settings)
    assert execution.job.id == run_a.job
    await execute(execution, asyncio.Event(), execution.fake)
    assert await states(worker_engine, run_a) == ("completed", "completed", "done", None)
    assert await result_rows(worker_engine, run_a) == [
        (0, "succeeded", 1, "echo: Q: q0"),
        (1, "succeeded", 1, "echo: Q: q1"),
        (2, "succeeded", 1, "echo: Q: q2"),
        (4, "pending", 0, None),
    ]
    assert await result_rows(worker_engine, other_org) == []


@pytest.mark.parametrize("after_claim", [False, True])
async def test_queued_stop_closes_the_job_without_invoking_fake(
    worker_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    world: World,
    app_sessions: Sessions,
    after_claim: bool,
) -> None:
    execution = await take(worker_engine, run_settings) if after_claim else None
    assert await stop(app_sessions, run_a, world.alice) == "cancelled"
    execution = execution or await take(worker_engine, run_settings)
    assert not await execution.initialize()
    assert await states(worker_engine, run_a) == ("cancelled", "cancelled", "done", None)
    assert await result_rows(worker_engine, run_a) == []


@pytest.mark.parametrize("authorized_first", [False, True])
async def test_stop_at_the_call_authorization_boundary(
    worker_engine: AsyncEngine,
    app_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    world: World,
    app_sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    authorized_first: bool,
) -> None:
    execution = await take(worker_engine, run_settings)
    assert await execution.initialize()
    stopping: asyncio.Task[str] | None = None
    async with app_engine.connect() as observer, asyncio.TaskGroup() as tasks:
        if authorized_first:
            reached: asyncio.Future[AsyncConnection] = asyncio.get_running_loop().create_future()
            release = asyncio.Event()
            original = execution._transaction  # pyright: ignore[reportPrivateUsage]

            @asynccontextmanager
            async def hold_authorization() -> AsyncGenerator[
                tuple[AsyncConnection, Target | None, datetime]
            ]:
                async with original() as state:
                    yield state
                    reached.set_result(state[0])
                    await release.wait()

            with monkeypatch.context() as patch:
                patch.setattr(execution, "_transaction", hold_authorization)
                authorizing = tasks.create_task(execution.next_call())
                async with asyncio.timeout(5):
                    holder = await reached
                stopping = tasks.create_task(stop(app_sessions, run_a, world.alice))
                await wait_for_blocker(observer, holder)
                release.set()
                await authorizing
        else:
            async with app_sessions.begin() as session:
                await session.execute(SET_ORG, {"v": str(run_a.org_id)})
                view = await cancel(
                    session,
                    OrgContext(run_a.org_id, world.alice, Role.OWNER),
                    run_a.experiment,
                    now=utc_now(),
                )
                assert view.experiment.status == "cancelling"
                authorizing = tasks.create_task(execution.next_call())
                await wait_for_blocker(observer, await session.connection())
    allowed = authorizing.result()
    if stopping is not None:
        assert stopping.result() == "cancelling"
        assert allowed is not None
        # The process can resume and invoke the fake after the Stop response.
        await execution.record(allowed, await execution.fake(allowed.input), 1)
        assert await execution.next_call() is None
    else:
        assert allowed is None
    assert await states(worker_engine, run_a) == ("cancelled", "cancelled", "done", None)
    assert await result_rows(worker_engine, run_a) == [
        (0, "succeeded", 1, "echo: Q: q0") if authorized_first else (0, "cancelled", 0, None),
        (1, "cancelled", 0, None),
        (2, "cancelled", 0, None),
    ]


async def test_commit_after_lease_expiry_does_not_dispatch(
    worker_engine: AsyncEngine,
    app_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    execution = await take(worker_engine, run_settings)
    assert await execution.initialize()
    async with worker_engine.begin() as conn:
        until = await set_lease(conn, run_a, 3)
    original = execution._transaction  # pyright: ignore[reportPrivateUsage]

    @asynccontextmanager
    async def hold_commit() -> AsyncGenerator[tuple[AsyncConnection, Target | None, datetime]]:
        async with original() as state:
            yield state
            async with app_engine.connect() as observer, asyncio.timeout(5):
                await wait_until(observer, until)

    with monkeypatch.context() as patch:
        patch.setattr(execution, "_transaction", hold_commit)
        with pytest.raises(LeaseLost):
            await execution.next_call()

    assert (await result_rows(worker_engine, run_a))[0] == (0, "running", 1, None)


@pytest.mark.parametrize("stop_first", [False, True])
async def test_finalization_and_stop_serialize_on_the_experiment(
    worker_engine: AsyncEngine,
    app_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    world: World,
    app_sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    stop_first: bool,
) -> None:
    execution = await take(worker_engine, run_settings)
    assert await execution.initialize()
    for _ in range(run_a.items):
        allowed = await execution.next_call()
        assert allowed is not None
        await execution.record(allowed, await execution.fake(allowed.input), 1)

    stopping: asyncio.Task[str] | None = None
    async with app_engine.connect() as observer, asyncio.TaskGroup() as tasks:
        if stop_first:
            async with app_sessions.begin() as session:
                await session.execute(SET_ORG, {"v": str(run_a.org_id)})
                view = await cancel(
                    session,
                    OrgContext(run_a.org_id, world.alice, Role.OWNER),
                    run_a.experiment,
                    now=utc_now(),
                )
                assert view.experiment.status == "cancelling"
                finalized = tasks.create_task(execution.next_call())
                await wait_for_blocker(observer, await session.connection())
        else:
            reached: asyncio.Future[AsyncConnection] = asyncio.get_running_loop().create_future()
            release = asyncio.Event()
            original = execution._set_run  # pyright: ignore[reportPrivateUsage]

            async def hold_finalization(
                conn: AsyncConnection,
                target: Target,
                status: str,
                finished_at: datetime | None = None,
                error_code: str | None = None,
            ) -> None:
                await original(conn, target, status, finished_at, error_code)
                assert status == "completed"
                reached.set_result(conn)
                await release.wait()

            monkeypatch.setattr(execution, "_set_run", hold_finalization)
            finalized = tasks.create_task(execution.next_call())
            async with asyncio.timeout(5):
                holder = await reached
            stopping = tasks.create_task(stop(app_sessions, run_a, world.alice))
            await wait_for_blocker(observer, holder)
            release.set()
    assert finalized.result() is None
    expected = "cancelled" if stop_first else "completed"
    if stopping is not None:
        assert stopping.result() == "completed"
    assert await states(worker_engine, run_a) == (expected, expected, "done", None)
    assert [row[1:3] for row in await result_rows(worker_engine, run_a)] == [("succeeded", 1)] * 3


async def test_cancel_checks_the_author_after_locking_the_experiment(
    run_a: Run,
    world: World,
    app_engine: AsyncEngine,
    app_sessions: Sessions,
    superuser_database_url: str,
) -> None:
    owner = create_engine(superuser_database_url)
    try:
        async with (
            owner.connect() as holder,
            app_engine.connect() as observer,
            holder.begin(),
        ):
            # Simulate a privileged author change while the normal app role tries Stop.
            await holder.execute(
                update(Experiment)
                .where(Experiment.id == run_a.experiment)
                .values(created_by=world.carol)
            )

            async def try_stop() -> None:
                with pytest.raises(Forbidden):
                    await stop(app_sessions, run_a, world.alice, Role.MEMBER)

            async with asyncio.TaskGroup() as tasks:
                waiting = tasks.create_task(try_stop())
                await wait_for_blocker(observer, holder)
                await holder.commit()
            waiting.result()
            await observer.execute(SET_ORG, {"v": str(run_a.org_id)})
            assert (
                await observer.scalar(
                    select(Experiment.status).where(
                        Experiment.org_id == run_a.org_id, Experiment.id == run_a.experiment
                    )
                )
                == "queued"
            )
    finally:
        await owner.dispose()


async def test_worker_refuses_fake_in_production(
    worker_engine: AsyncEngine, run_settings: RunSettings, run_a: Run
) -> None:
    execution = await take(worker_engine, run_settings, prod=True)
    assert not await execution.initialize()
    assert await states(worker_engine, run_a) == ("failed", "failed", "failed", "model_unavailable")
    assert [row[1:3] for row in await result_rows(worker_engine, run_a)] == [("not_run", 0)] * 3


async def test_mismatched_target_fails_without_reading_or_writing_other_tenant_data(
    worker_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    world: World,
    superuser_database_url: str,
) -> None:
    owner = create_engine(superuser_database_url)
    try:
        async with owner.begin() as conn:
            # Simulate damaged queue metadata in the disposable test cluster, past its composite FK.
            await conn.execute(text("SET LOCAL session_replication_role = 'replica'"))
            await conn.execute(update(Job).where(Job.id == run_a.job).values(org_id=world.org_b))
    finally:
        await owner.dispose()
    execution = await take(worker_engine, run_settings)

    async def forbidden_call(_call: Call) -> Answer:
        pytest.fail("missing target must not invoke fake")

    await execute(execution, asyncio.Event(), forbidden_call)
    async with worker_engine.begin() as conn:
        failure = (
            await conn.execute(select(Job.state, Job.error_code).where(Job.id == run_a.job))
        ).one()
        assert failure == ("failed", "target_missing")
        await conn.execute(SET_ORG, {"v": str(run_a.org_id)})
        assert (
            await conn.scalar(
                select(Experiment.status).where(
                    Experiment.org_id == run_a.org_id, Experiment.id == run_a.experiment
                )
            )
            == "queued"
        )
    assert await result_rows(worker_engine, run_a) == []
    assert await claim(worker_engine, run_settings) is None


async def test_cascade_removes_a_claimed_job(
    worker_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    app_sessions: Sessions,
    world: World,
) -> None:
    execution = await take(worker_engine, run_settings)
    assert await stop(app_sessions, run_a, world.alice) == "cancelled"
    async with app_sessions.begin() as session:
        await session.execute(SET_ORG, {"v": str(run_a.org_id)})
        await session.execute(
            delete(Project).where(Project.org_id == run_a.org_id, Project.id == run_a.project)
        )
    with pytest.raises(LeaseLost):
        await execution.initialize()
    async with worker_engine.connect() as conn:
        assert await conn.scalar(select(Job.id).where(Job.id == run_a.job)) is None


async def test_initialization_retries_a_rolled_back_deadlock(
    worker_engine: AsyncEngine,
    run_settings: RunSettings,
    run_a: Run,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Deadlock(Exception):
        sqlstate = "40P01"

    execution = await take(worker_engine, run_settings)
    original = execution._transaction  # pyright: ignore[reportPrivateUsage]
    attempts = 0

    @asynccontextmanager
    async def deadlock_once() -> AsyncGenerator[tuple[AsyncConnection, Target | None, datetime]]:
        nonlocal attempts
        async with original() as state:
            attempts += 1
            yield state
            if attempts == 1:
                raise DBAPIError(None, None, Deadlock())

    monkeypatch.setattr(execution, "_transaction", deadlock_once)
    assert await execution.initialize()
    assert attempts == 2
    assert await states(worker_engine, run_a) == ("running", "running", "running", None)
    assert await result_rows(worker_engine, run_a) == [
        (index, "pending", 0, None) for index in range(run_a.items)
    ]
