"""Exercise the change from one original per run to one per cell under FORCE RLS."""

import uuid

import anyio
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from world import SET_ORG, Run, World, seed_run

pytestmark = pytest.mark.anyio
Sessions = async_sessionmaker[AsyncSession]


async def context(conn: AsyncConnection, run: Run, actor: uuid.UUID) -> None:
    await conn.execute(SET_ORG, {"v": str(run.org_id)})
    await conn.execute(text("SELECT set_config('app.user_id',:user,true)"), {"user": str(actor)})


async def original(
    conn: AsyncConnection, run: Run, cell: uuid.UUID, reservation: uuid.UUID, *, reuse: bool = False
) -> None:
    args = dict(org=run.org_id, eid=run.experiment, cid=cell, version=run.version, rid=reservation)
    await conn.execute(
        text("""INSERT INTO experiment_cells
        (id,org_id,experiment_id,prompt_version_id,provider,model,max_output_tokens,status,
         created_at,reservation_id,snapshot,reserved_usd)
        VALUES (:cid,:org,:eid,:version,'groq','offline',16,'queued',clock_timestamp(),:rid,'{}',1)
        """),
        args,
    )
    if not reuse:
        await conn.execute(
            text("""INSERT INTO budget_ledger
                (id,org_id,kind,subtype,amount_usd,actor_user_id,reservation_id,
                 experiment_id,cell_id,snapshot)
                VALUES (:rid,:org,'reserve','original',1,current_setting('app.user_id')::uuid,
                        :rid,:eid,:cid,'{}')"""),
            args,
        )


async def released_run(app_engine: AsyncEngine, run: Run, actor: uuid.UUID) -> uuid.UUID:
    """Replace the fake seed with a closed priced run, deleting it but retaining its ledger."""
    reservation = uuid.uuid4()
    async with app_engine.begin() as conn:
        await context(conn, run, actor)
        args = dict(org=run.org_id, eid=run.experiment)
        await conn.execute(text("INSERT INTO budget_pools(org_id) VALUES (:org)"), args)
        await close_and_delete(conn, run)
        await recreate(conn, run, actor)
        await original(conn, run, run.cell, reservation)
        await release(conn, run)
        await close_and_delete(conn, run)
    return reservation


async def release(conn: AsyncConnection, run: Run) -> None:
    await conn.execute(
        text("""INSERT INTO budget_ledger
        (org_id,kind,amount_usd,actor_user_id,reservation_id,experiment_id,cell_id)
        SELECT org_id,'release',amount_usd,actor_user_id,id,experiment_id,cell_id
        FROM budget_ledger WHERE org_id=:org AND experiment_id=:eid AND subtype='original'"""),
        dict(org=run.org_id, eid=run.experiment),
    )


async def close_and_delete(conn: AsyncConnection, run: Run) -> None:
    args = dict(org=run.org_id, eid=run.experiment)
    await conn.execute(
        text("""UPDATE experiment_cells SET status='cancelled'
        WHERE org_id=:org AND experiment_id=:eid"""),
        args,
    )
    await conn.execute(
        text("""UPDATE experiments SET status='cancelled'
        WHERE org_id=:org AND id=:eid"""),
        args,
    )
    assert (
        await conn.execute(
            text("""DELETE FROM experiments
        WHERE org_id=:org AND id=:eid"""),
            args,
        )
    ).rowcount == 1


async def recreate(conn: AsyncConnection, run: Run, actor: uuid.UUID) -> None:
    await conn.execute(
        text("""INSERT INTO experiments
        (id,org_id,project_id,dataset_id,created_by,name,status,created_at)
        VALUES (:eid,:org,:project,:dataset,:actor,'repeat','queued',clock_timestamp())"""),
        dict(
            eid=run.experiment,
            org=run.org_id,
            project=run.project,
            dataset=run.dataset,
            actor=actor,
        ),
    )


async def test_deleted_uuid_before_matrix_index(
    app_engine: AsyncEngine, app_sessions: Sessions, world: World, alembic_config: Config
) -> None:
    await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0013")
    try:
        run = await seed_run(app_sessions, world.org_a, world.alice)
        reservation = await released_run(app_engine, run, world.alice)
        async with app_engine.connect() as conn:
            await context(conn, run, world.alice)
            await recreate(conn, run, world.alice)
            await original(conn, run, run.cell, reservation, reuse=True)
            await conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))
            with pytest.raises(IntegrityError, match="uq_budget_original"):
                await original(conn, run, uuid.uuid4(), uuid.uuid4())
    finally:
        await anyio.to_thread.run_sync(command.upgrade, alembic_config, "head")


async def test_deleted_uuid_and_independent_ledger_guard(
    app_engine: AsyncEngine, app_sessions: Sessions, world: World, superuser_database_url: str
) -> None:
    run = await seed_run(app_sessions, world.org_a, world.alice)
    reservation = await released_run(app_engine, run, world.alice)
    async with app_engine.connect() as conn:
        await context(conn, run, world.alice)
        with pytest.raises(ProgrammingError, match="row-level security"):
            await recreate(conn, run, world.alice)

    # Roll back each negative control, including its DDL.
    # After removing only the parent guard, the original must still be rejected.
    from benchpress_api.db import create_engine

    controls = create_engine(superuser_database_url)
    try:
        for weaken_ledger in (False, True):
            async with controls.connect() as conn:
                await conn.execute(text("DROP POLICY unused_experiment_id ON experiments"))
                if weaken_ledger:
                    await conn.execute(
                        text("""ALTER POLICY app_append ON budget_ledger
                        WITH CHECK (org_id=current_setting('app.org_id')::uuid)""")
                    )
                await conn.execute(text("SET LOCAL ROLE benchpress_app"))
                assert await conn.scalar(text("SELECT current_user")) == "benchpress_app"
                await context(conn, run, world.alice)
                await recreate(conn, run, world.alice)
                await original(conn, run, run.cell, reservation, reuse=True)
                if weaken_ledger:
                    await original(conn, run, uuid.uuid4(), uuid.uuid4())
                    await conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                    assert (
                        await conn.scalar(
                            text("""SELECT count(*) FROM budget_ledger
                        WHERE org_id=:org AND subtype='original'"""),
                            {"org": run.org_id},
                        )
                        == 2
                    )
                else:
                    with pytest.raises(ProgrammingError, match="row-level security"):
                        await original(conn, run, uuid.uuid4(), uuid.uuid4())
    finally:
        await controls.dispose()
    async with app_engine.connect() as conn:
        await context(conn, run, world.alice)
        assert not await conn.scalar(text("SELECT count(*) FROM experiments"))
        assert not await conn.scalar(text("SELECT count(*) FROM experiment_cells"))
        assert (
            await conn.execute(
                text("""SELECT count(*),sum(amount_usd),
            bool_and(reservation_id=:rid) FROM budget_ledger"""),
                {"rid": reservation},
            )
        ).one() == (
            2,
            2,
            True,
        )


@pytest.mark.parametrize("kind", ["priced", "deleted", "fake", "single"])
async def test_downgrade_matrix_guards(
    app_engine: AsyncEngine, app_sessions: Sessions, world: World, alembic_config: Config, kind: str
) -> None:
    run = await seed_run(app_sessions, world.org_a, world.alice)
    async with app_engine.begin() as conn:
        await context(conn, run, world.alice)
        if kind == "fake":
            await conn.execute(
                text("""INSERT INTO experiment_cells
                (id,org_id,experiment_id,prompt_version_id,provider,model,max_output_tokens,
                 status,created_at)
                SELECT gen_random_uuid(),org_id,experiment_id,prompt_version_id,
                provider,model,max_output_tokens,status,created_at FROM experiment_cells
                WHERE org_id=:org AND id=:cid"""),
                {"org": run.org_id, "cid": run.cell},
            )
        else:
            await close_and_delete(conn, run)
            await conn.execute(
                text("INSERT INTO budget_pools(org_id) VALUES (:org)"), {"org": run.org_id}
            )
            await recreate(conn, run, world.alice)
            await original(conn, run, run.cell, uuid.uuid4())
            if kind != "single":
                await original(conn, run, uuid.uuid4(), uuid.uuid4())
            if kind == "deleted":
                await release(conn, run)
                await close_and_delete(conn, run)
    try:
        if kind == "single":
            await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0013")
        else:
            index = "require_single_original" if kind == "deleted" else "require_single_cell"
            with pytest.raises(IntegrityError, match=index):
                await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0013")
        async with app_engine.connect() as conn:
            await context(conn, run, world.alice)
            cells = await conn.scalar(text("SELECT count(*) FROM experiment_cells"))
            originals = await conn.scalar(
                text("SELECT count(*) FROM budget_ledger WHERE subtype='original'")
            )
            assert (cells, originals) == {
                "single": (1, 1),
                "priced": (2, 2),
                "deleted": (0, 2),
                "fake": (2, 0),
            }[kind]
            assert await conn.scalar(
                text("""SELECT EXISTS(SELECT FROM pg_policies
                WHERE tablename='experiments' AND policyname='unused_experiment_id')""")
            ) == (kind != "single")
    finally:
        await anyio.to_thread.run_sync(command.upgrade, alembic_config, "head")
