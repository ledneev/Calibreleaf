"""Exercise the actual app and worker privileges, independent of the admission code."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api.run_settings import RunSettings
from benchpress_worker.queue import Claim

from worker_support import set_lease, take
from world import SET_ORG, Run, World, add_results, seed_run

pytestmark = pytest.mark.anyio
Sessions = async_sessionmaker[AsyncSession]
RULES = ({"kind": "json_valid"}, {"kind": "json_schema", "schema_text": "{}"})

INSERT = text("""INSERT INTO check_results(org_id,experiment_id,result_id,position,
              generation,passed,detail_code) VALUES(:org,:eid,:rid,:i,:gen,:passed,:detail)""")


async def claim_context(conn: AsyncConnection, job: Claim) -> None:
    await conn.execute(SET_ORG, {"v": str(job.org_id)})
    await conn.execute(
        text("""select set_config('app.claim_id',:job,true),
                               set_config('app.claim_token',:token,true)"""),
        dict(job=str(job.id), token=str(job.token)),
    )


async def app_context(conn: AsyncConnection, run: Run, actor: uuid.UUID) -> None:
    await conn.execute(SET_ORG, {"v": str(run.org_id)})
    await conn.execute(text("select set_config('app.user_id',:u,true)"), {"u": str(actor)})


async def test_definitions_must_be_complete_and_cannot_grow_after_commit(
    world: World,
    app_engine: AsyncEngine,
    app_sessions: Sessions,
    worker_engine: AsyncEngine,
) -> None:
    a = await seed_run(app_sessions, world.org_a, world.alice, checks=RULES)
    b = await seed_run(app_sessions, world.org_b, world.bob, checks=RULES)
    create = text("""INSERT INTO experiments(id,org_id,project_id,dataset_id,created_by,name,
         status,created_at,check_count,check_profile)
         SELECT :id,org_id,project_id,dataset_id,created_by,name,status,created_at,
                check_count,check_profile FROM experiments WHERE id=:eid""")
    rule = text("""INSERT INTO experiment_checks(org_id,experiment_id,position,kind)
                  VALUES(:org,:eid,:i,'json_valid')""")
    for mode in ("missing", "early", "context"):
        fresh = uuid.uuid4()
        with pytest.raises(IntegrityError, match="incomplete experiment checks"):
            async with app_engine.begin() as conn:
                await app_context(conn, a, world.alice)
                assert (await conn.execute(create, dict(id=fresh, eid=a.experiment))).rowcount == 1
                await conn.execute(rule, dict(org=a.org_id, eid=fresh, i=1))
                if mode == "early":
                    await conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                elif mode == "context":
                    await conn.execute(rule, dict(org=a.org_id, eid=fresh, i=2))
                    await conn.execute(SET_ORG, {"v": str(b.org_id)})
    for engine in (app_engine, worker_engine):
        async with engine.connect() as conn:
            for run in (a, b):
                for table in ("experiment_checks", "check_results"):
                    assert await conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
                await conn.execute(SET_ORG, {"v": str(run.org_id)})
                assert (
                    await conn.scalars(text("SELECT experiment_id FROM experiment_checks"))
                ).all() == [run.experiment] * 2
                await conn.commit()
    async with app_engine.begin() as conn:
        await app_context(conn, a, world.alice)
        for org, eid, i in [
            (b.org_id, b.experiment, 1),
            (a.org_id, b.experiment, 1),
            (a.org_id, a.experiment, 3),
        ]:
            with pytest.raises(ProgrammingError, match="row-level security"):
                async with conn.begin_nested():
                    await conn.execute(rule, dict(org=org, eid=eid, i=i))
        with pytest.raises(IntegrityError, match="pk_experiment_checks"):
            async with conn.begin_nested():
                await conn.execute(rule, dict(org=a.org_id, eid=a.experiment, i=1))
        assert await conn.scalar(text("select count(*) from experiments")) == 1
        for sql in (
            "UPDATE experiments SET check_count=3",
            "DELETE FROM experiment_checks",
            "UPDATE experiment_checks SET kind='contains'",
            "INSERT INTO check_results DEFAULT VALUES",
        ):
            with pytest.raises(ProgrammingError, match="permission denied"):
                async with conn.begin_nested():
                    await conn.execute(text(sql))


async def test_complete_fake_outcomes_are_immutable_even_under_a_replacement_claim(
    world: World,
    app_engine: AsyncEngine,
    app_sessions: Sessions,
    worker_engine: AsyncEngine,
) -> None:
    run = await seed_run(app_sessions, world.org_a, world.alice, checks=RULES)
    with pytest.raises(IntegrityError, match="invalid checked success transition"):
        await add_results(worker_engine, run, status="succeeded")
    settings = RunSettings()
    worker = await take(worker_engine, settings)
    assert await worker.initialize()
    call = await worker.next_call()
    assert call
    values = dict(
        org=run.org_id,
        eid=run.experiment,
        rid=call.id,
        i=1,
        gen=1,
        passed=None,
        detail="evaluator_error",
    )
    finish = text("UPDATE results SET status='succeeded',output_text='safe' WHERE id=:rid")
    for n in (0, 1):
        with pytest.raises(IntegrityError, match="incomplete check results"):
            async with worker_engine.begin() as conn:
                await claim_context(conn, worker.job)
                assert (await conn.execute(finish, dict(rid=call.id))).rowcount == 1
                if n:
                    await conn.execute(INSERT, values)
    with pytest.raises(IntegrityError, match="incomplete checked success"):
        async with worker_engine.begin() as conn:
            await claim_context(conn, worker.job)
            await conn.execute(text("UPDATE results SET status='succeeded' WHERE id=:rid"), values)
            await conn.execute(INSERT, [values, values | dict(i=2)])
    async with worker_engine.begin() as conn:
        await claim_context(conn, worker.job)
        assert await conn.scalar(text("SELECT count(*) FROM check_results")) == 0
        assert (
            await conn.scalar(text("SELECT status FROM results WHERE id=:rid"), {"rid": call.id})
            == "running"
        )
        with pytest.raises(ProgrammingError, match="row-level security"):
            async with conn.begin_nested():
                await conn.execute(INSERT, values)
        assert (await conn.execute(finish, dict(rid=call.id))).rowcount == 1
        for patch in (dict(gen=2), dict(org=world.org_b), dict(eid=uuid.uuid4())):
            with pytest.raises(ProgrammingError, match="row-level security"):
                async with conn.begin_nested():
                    await conn.execute(INSERT, values | patch)
        for patch in (
            dict(passed=True),
            dict(passed=False, detail=None),
            dict(detail=None),
            dict(detail="not_a_code"),
        ):
            with pytest.raises(IntegrityError, match="ck_check_results_detail"):
                async with conn.begin_nested():
                    await conn.execute(INSERT, values | patch)
        for expired in (False, True):
            with pytest.raises(ProgrammingError, match="row-level security"):
                async with conn.begin_nested():
                    if expired:
                        await set_lease(conn, run, -1)
                    else:
                        await conn.execute(text("select set_config('app.claim_token','-1',true)"))
                    await conn.execute(INSERT, values)
        await conn.execute(INSERT, [values, values | dict(i=2)])
    for engine in (app_engine, worker_engine):
        async with engine.begin() as conn:
            assert await conn.scalar(text("select count(*) from check_results")) == 0
            for org, n in [(world.org_b, 0), (run.org_id, 2)]:
                await conn.execute(SET_ORG, {"v": str(org)})
                assert (
                    await conn.scalar(
                        text("SELECT count(*) FROM check_results WHERE passed IS NULL")
                    )
                    == n
                )
            for sql in ("UPDATE check_results SET passed=true", "DELETE FROM check_results"):
                with pytest.raises(ProgrammingError, match="permission denied"):
                    async with conn.begin_nested():
                        await conn.execute(text(sql))
            # Clear the local GUC while the same physical connection still has a visible pair.
            await conn.execute(SET_ORG, {"v": ""})
            assert await conn.scalar(text("select count(*) from check_results")) == 0
    async with worker_engine.begin() as conn:
        await set_lease(conn, run, -1)
    replacement = await take(worker_engine, settings)
    assert replacement.job.takeover and replacement.job.token > worker.job.token
    assert await replacement.initialize()
    sibling = await seed_run(app_sessions, world.org_a, world.alice, checks=RULES)
    async with worker_engine.begin() as conn:
        await claim_context(conn, replacement.job)
        for change in ("attempts=2", "status='running'", "output_text='different'"):
            with pytest.raises(IntegrityError, match="invalid checked success transition"):
                async with conn.begin_nested():
                    await conn.execute(
                        text(f"UPDATE results SET {change} WHERE id=:id"), {"id": call.id}
                    )
        with pytest.raises(IntegrityError, match="pk_check_results"):
            async with conn.begin_nested():
                await conn.execute(INSERT, values)
        with pytest.raises(IntegrityError, match="fk_check_results_org_id_experiment_checks"):
            async with conn.begin_nested():
                await conn.execute(INSERT, values | dict(i=3))
        with pytest.raises(ProgrammingError, match="row-level security"):
            async with conn.begin_nested():
                await conn.execute(INSERT, values | dict(eid=sibling.experiment))
        assert await conn.scalar(text("select count(*) from check_results")) == 2
        for sql in (
            "INSERT INTO experiment_checks DEFAULT VALUES",
            "DELETE FROM experiment_checks",
            "UPDATE experiment_checks SET position=3",
        ):
            with pytest.raises(ProgrammingError, match="permission denied"):
                async with conn.begin_nested():
                    await conn.execute(text(sql))
    async with app_engine.begin() as conn:
        await app_context(conn, run, world.alice)
        delete = text("DELETE FROM experiments WHERE id=:eid")
        assert (await conn.execute(delete, {"eid": run.experiment})).rowcount == 0
        await conn.execute(
            text("UPDATE experiment_cells SET status='cancelled' WHERE id=:cell"),
            {"cell": run.cell},
        )
        await conn.execute(
            text("UPDATE experiments SET status='cancelled' WHERE id=:eid"), {"eid": run.experiment}
        )
        assert (await conn.execute(delete, {"eid": run.experiment})).rowcount == 1
        assert await conn.scalar(text("SELECT count(*) FROM check_results")) == 0
        assert await conn.scalar(text("SELECT count(*) FROM experiment_checks")) == 2
