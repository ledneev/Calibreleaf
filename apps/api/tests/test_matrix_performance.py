"""Opt-in, offline PR-5a measurements. Run alone on a quiet PostgreSQL 18 host."""

import asyncio
import json
import math
import os
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from time import perf_counter
from typing import Any

import pytest
from financial_support import Demo, configure_matrix, deliver, estimate_matrix, last_slot
from financial_support import demo as demo
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api.db import create_engine
from benchpress_api.repositories import experiment_history as history
from benchpress_api.settings import Settings
from benchpress_api.tenancy import OrgContext, Role
from benchpress_worker import execution, queue
from benchpress_worker.financial import Candidate, FinancialExecution, Send
from benchpress_worker.runner import execute

from world import SET_ORG, Run, World, seed_run, sign_in

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        os.getenv("BENCHPRESS_TEST_MATRIX_PERF") != "1",
        reason="dedicated PR-5a PostgreSQL performance gate",
    ),
]

WARM = 3
SAMPLES = 20
REPEATS = WARM + SAMPLES


def report(label: str, values: list[float], *, per_sample: int = 1) -> float:
    assert len(values) == REPEATS * per_sample
    ordered = sorted(values[WARM * per_sample :])
    p95 = ordered[math.ceil(0.95 * len(ordered)) - 1]
    print(
        f"{label} warm={WARM * per_sample} n={len(ordered)} p95_ms={p95 * 1000:.3f} "
        f"max_including_warmup_ms={max(values) * 1000:.3f}"
    )
    return p95


async def role(conn: AsyncConnection, expected: str) -> None:
    row = (
        await conn.execute(
            text("""
        SELECT current_user,rolsuper,rolbypassrls,current_setting('server_version_num')::int
        FROM pg_roles WHERE rolname=current_user
    """)
        )
    ).one()
    assert tuple(row[0:3]) == (expected, False, False) and row[3] // 10000 == 18
    assert await conn.scalar(
        text("""SELECT count(*)=4 AND
        bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class WHERE relname IN
        ('experiments','experiment_cells','results','budget_ledger')""")
    )
    print(f"postgres={row[3]} role={expected} superuser=false bypass=false force=true")


async def seed_history(
    sessions: async_sessionmaker[AsyncSession], worker: AsyncEngine, ctx: OrgContext, cells: int
) -> Run:
    """One old fake launch and 9999 priced launches. Only populate the two heavy pages."""
    run = await seed_run(sessions, ctx.org_id, ctx.user_id, items=200 // cells)
    args = dict(
        org=ctx.org_id,
        actor=ctx.user_id,
        project=run.project,
        dataset=run.dataset,
        prompt=run.prompt,
        v1=run.version,
        v2=uuid.uuid4(),
        cells=cells,
    )
    async with sessions() as db, db.begin():
        await db.execute(SET_ORG, {"v": str(ctx.org_id)})
        await db.execute(text("SELECT set_config('app.user_id',:v,true)"), {"v": str(ctx.user_id)})
        await db.execute(text("INSERT INTO budget_pools(org_id) VALUES (:org)"), args)
        await db.execute(
            text("""
            INSERT INTO budget_ledger(org_id,kind,amount_usd,actor_user_id,pool_operation_id,
                pool_revision) VALUES(:org,'pool_set',100000,:actor,gen_random_uuid(),1)
        """),
            args,
        )
        await db.execute(
            text("""
            INSERT INTO prompt_versions(org_id,id,prompt_id,version,system,user_template,
                variables,created_by,created_at)
            VALUES(:org,:v2,:prompt,2,'','{{q}}',ARRAY['q'],:actor,now())
        """),
            args,
        )
        await db.execute(
            text("""
            INSERT INTO experiments (id,org_id,project_id,dataset_id,name,status,
                created_at,created_by)
            SELECT gen_random_uuid(),:org,:project,:dataset,'Benchmark '||n,'queued',
                now()+n*interval '1 second',:actor FROM generate_series(1,9999) n
        """),
            args,
        )
        await db.execute(
            text("""
            INSERT INTO experiment_cells (org_id,experiment_id,prompt_version_id,provider,model,
                max_output_tokens,status,created_at,reservation_id,snapshot,reserved_usd)
            SELECT :org,id,CASE WHEN n%2=0 THEN CAST(:v2 AS uuid) ELSE CAST(:v1 AS uuid) END,
                'groq','offline-'||((n+1)/2),16,'queued',created_at,gen_random_uuid(),
                jsonb_build_object('cell_count',CAST(:cells AS int),'output_bytes',16384),1
            FROM experiments CROSS JOIN generate_series(1,CAST(:cells AS int)) n
            WHERE org_id=:org AND project_id=:project AND name LIKE 'Benchmark %'
        """),
            args,
        )
        await db.execute(
            text("""
            INSERT INTO budget_ledger(id,org_id,kind,subtype,amount_usd,actor_user_id,
                reservation_id,experiment_id,cell_id,snapshot)
            SELECT reservation_id,org_id,'reserve','original',reserved_usd,:actor,
                reservation_id,experiment_id,id,snapshot FROM experiment_cells
            WHERE org_id=:org AND reservation_id IS NOT NULL
        """),
            args,
        )
        await db.execute(
            text("""
            INSERT INTO job_queue(id,org_id,cell_id) SELECT gen_random_uuid(),org_id,id
            FROM experiment_cells WHERE org_id=:org AND reservation_id IS NOT NULL
        """),
            args,
        )

    async with worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(ctx.org_id)})
        await conn.execute(
            text("""
            UPDATE experiments SET status='completed',finished_at=created_at+interval '1 second'
            WHERE org_id=:org AND project_id=:project AND name IN (
                SELECT 'Benchmark '||n FROM generate_series(1,9999) n WHERE
                n>=9975 OR n BETWEEN 4975 AND 4999)
        """),
            args,
        )
        await conn.execute(
            text("""
            UPDATE experiment_cells c SET status='completed',finished_at=e.finished_at
            FROM experiments e WHERE e.org_id=:org AND e.status='completed'
                AND (c.org_id,c.experiment_id)=(e.org_id,e.id)
        """),
            args,
        )
        jobs = (
            await conn.execute(
                text("""
            UPDATE job_queue j SET state='running',lease_until=clock_timestamp()+interval '10 min',
                claim_token=1 FROM experiment_cells c
            WHERE j.org_id=:org AND (j.org_id,j.cell_id)=(c.org_id,c.id) AND c.status='completed'
            RETURNING j.id,j.cell_id
        """),
                args,
            )
        ).all()
        assert len(jobs) == 50 * cells
        inserted = await conn.execute(
            text("""
            INSERT INTO results(org_id,cell_id,dataset_id,item_idx,status)
            SELECT :org,c.id,:dataset,idx,'pending'
            FROM experiment_cells c CROSS JOIN generate_series(0,200/CAST(:cells AS int)-1) idx
            WHERE c.org_id=:org AND c.status='completed'
        """),
            args,
        )
        assert inserted.rowcount == 10_000
        await conn.execute(
            text("""
            UPDATE results SET status='succeeded',attempts=1,input_tokens=8,output_tokens=4,
                estimated_input_tokens=522,row_estimate_usd=0.001,cost_basis='measured',
                cost_usd=0.000016 WHERE org_id=:org AND dataset_id=:dataset
        """),
            args,
        )
        for job, cell in jobs:
            await conn.execute(
                text("""
                SELECT set_config('app.claim_id',:id,true),set_config('app.claim_token','1',true)
            """),
                {"id": str(job)},
            )
            actual = await conn.execute(
                text("""
                INSERT INTO budget_ledger(org_id,kind,amount_usd,reservation_id,experiment_id,
                    cell_id,result_id,generation,result_status,basis,input_tokens,output_tokens)
                SELECT r.org_id,'actual',r.cost_usd,c.reservation_id,c.experiment_id,r.cell_id,
                    r.id,1,r.status,r.cost_basis,8,4 FROM results r JOIN experiment_cells c
                    ON (c.org_id,c.id)=(r.org_id,r.cell_id) WHERE r.org_id=:org AND c.id=:cell
            """),
                {"org": ctx.org_id, "cell": cell},
            )
            assert actual.rowcount == 200 // cells
            await conn.execute(
                text("""
                INSERT INTO budget_ledger(org_id,kind,amount_usd,reservation_id,
                    experiment_id,cell_id)
                SELECT org_id,'release',reserved_usd-:amount,reservation_id,experiment_id,id
                FROM experiment_cells WHERE org_id=:org AND id=:cell
            """),
                {"org": ctx.org_id, "cell": cell, "amount": Decimal("0.000016") * (200 // cells)},
            )
        await conn.execute(
            text("""
            UPDATE job_queue SET state='done',lease_until=NULL WHERE org_id=:org AND state='running'
        """),
            args,
        )
    return run


def plan_summary(node: dict[str, Any]) -> list[dict[str, Any]]:
    # Keep execution metrics, never SQL filters, user ids or query parameters.
    fields = (
        "Node Type",
        "Relation Name",
        "Index Name",
        "Subplan Name",
        "Actual Rows",
        "Actual Loops",
        "Shared Hit Blocks",
        "Shared Read Blocks",
        "Actual Total Time",
    )
    return [{k: node[k] for k in fields if k in node}] + [
        n for child in node.get("Plans", []) for n in plan_summary(child)
    ]


async def history_samples(
    db: AsyncSession, ctx: OrgContext, run: Run, cells: int
) -> dict[str, float]:
    await db.execute(SET_ORG, {"v": str(ctx.org_id)})
    await db.execute(text("SELECT set_config('app.user_id',:v,true)"), {"v": str(ctx.user_id)})
    conn = await db.connection()
    await role(conn, "benchpress_app")
    records = (
        await db.execute(
            text("""
        SELECT created_at,id FROM experiments WHERE org_id=:org AND project_id=:p
        ORDER BY created_at DESC,id DESC
    """),
            {"org": ctx.org_id, "p": run.project},
        )
    ).all()
    assert len(records) == 10000
    captured: list[tuple[str, tuple[Any, ...]]] = []

    def capture(
        _: Any, _cursor: Any, sql: str, values: tuple[Any, ...], _ctx: Any, _multi: bool
    ) -> None:
        captured.append((sql, values))

    times: dict[str, float] = {}
    for label, idx, before in [("first", 0, False), ("deep", 5000, False), ("reverse", 5000, True)]:
        anchor = records[idx + 25 if before else idx - 1]
        cursor: tuple[datetime, uuid.UUID] | None = (anchor[0], anchor[1]) if idx else None
        values: list[float] = []
        expected = [r[1] for r in records[idx : idx + 25]]
        event.listen(conn.sync_connection, "before_cursor_execute", capture)
        for _ in range(REPEATS):
            captured.clear()
            started = perf_counter()
            page = await history.list_page(
                db,
                ctx,
                run.project,
                limit=25,
                status=None,
                dataset_id=None,
                search=None,
                cursor=cursor,
                before=before,
            )
            values.append(perf_counter() - started)
            assert len(captured) == 1 and len(page) == 25 * cells
            assert list(dict.fromkeys(r.id for r in page)) == expected
            assert all(
                r.resolved_rows == r.measured_actuals == 200 // cells
                and r.released
                and r.measured_usd == Decimal("0.000016") * (200 // cells)
                for r in page
            )
        event.remove(conn.sync_connection, "before_cursor_execute", capture)
        sql, params = captured[0]
        plan = (
            await conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
        ).scalar_one()
        nodes = plan_summary(plan[0]["Plan"])
        assert [n["Actual Rows"] for n in nodes if n.get("Subplan Name") == "CTE candidates"] == [
            26
        ]
        assert [n["Actual Rows"] for n in nodes if n.get("Subplan Name") == "CTE page"] == [25]
        print(f"plan cells={cells} page={label} " + json.dumps(nodes, separators=(",", ":")))
        times[label] = report(f"history cells={cells} page={label} ids=25 queries=1", values)
    return times


async def test_history(
    world: World,
    app_sessions: async_sessionmaker[AsyncSession],
    worker_engine: AsyncEngine,
    settings: Settings,
) -> None:
    print(
        "history projects=2 organizations=2 runs_per_project=10000 rows_per_heavy_run=200 "
        "heavy_runs_per_project=50"
    )
    a = OrgContext(world.org_a, world.alice, Role.OWNER)
    b = OrgContext(world.org_b, world.bob, Role.OWNER)
    one = await seed_history(app_sessions, worker_engine, a, 1)
    four = await seed_history(app_sessions, worker_engine, b, 4)
    owner = create_engine(settings.migrations_database_url.get_secret_value())
    try:
        async with owner.begin() as conn:
            await conn.execute(
                text("ANALYZE experiments,experiment_cells,datasets,results,budget_ledger")
            )
    finally:
        await owner.dispose()
    async with app_sessions() as db, db.begin():
        control = await history_samples(db, a, one, 1)
    async with app_sessions() as db, db.begin():
        matrix = await history_samples(db, b, four, 4)
    ratios = {k: round(matrix[k] / v, 3) for k, v in control.items()}
    print(f"history p95 ratios={ratios}")
    assert len(ratios) == 3 and all(matrix[k] <= 2 * v for k, v in control.items())


async def fund(demo: Demo) -> None:
    async with demo.worker.connect() as conn:
        await role(conn, "benchpress_worker")
    owner = await sign_in(demo.client, "alice@example.com")
    result = await demo.client.put(
        demo.budget_url,
        headers=owner,
        json={"amount_usd": "100", "operation_id": str(uuid.uuid4())},
    )
    assert result.status_code == 200
    demo.headers = await sign_in(demo.client, "carol@example.com")


@pytest.mark.parametrize("demo", [{"rows": 5000}], indirect=True)
async def test_admission(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    await fund(demo)
    selection = await configure_matrix(demo, monkeypatch)
    estimate: list[float] = []
    launch: list[float] = []
    for _ in range(REPEATS):
        demo.body["id"] = str(uuid.uuid4())
        start = perf_counter()
        quote = await estimate_matrix(demo, selection)
        estimate.append(perf_counter() - start)
        assert quote["base_calls"] == quote["max_calls"] == 20_000
        start = perf_counter()
        run = await demo.launch()
        launch.append(perf_counter() - start)
        assert run["total"] == 20_000 and run["open_reservations"] == 4
        # Quota is independent for every sample. Retain the immutable history.
        stop = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
        assert stop.json()["open_reservations"] == 0 and stop.json()["unstarted_rows"] == 20_000
        assert (await demo.client.delete(demo.experiment, headers=demo.headers)).status_code == 204
    ep = report("FastAPI estimate 4x5000", estimate)
    lp = report("FastAPI launch 4x5000", launch)
    assert max(estimate + launch) < 15 and max(ep, lp) <= 10
    assert demo.methods == ["GET"]


@pytest.mark.parametrize("demo", [{"rows": 5000}], indirect=True)
async def test_authorize(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    await fund(demo)
    await estimate_matrix(demo, await configure_matrix(demo, monkeypatch))
    original_lock = execution.lock_org
    timings: dict[str, dict[str, list[float]]] = {
        phase: {name: [] for name in ("wall", "lock_wait", "lock_held")}
        for phase in ("first", "last")
    }
    acquired: dict[AsyncConnection, float] = {}

    async def race(a: FinancialExecution, b: FinancialExecution, phase: str) -> list[Send | None]:
        times: dict[str, list[float]] = timings[phase]

        async def measured_lock(conn: AsyncConnection, org: uuid.UUID) -> None:
            start = perf_counter()
            await original_lock(conn, org)
            acquired[conn] = perf_counter()
            times["lock_wait"].append(acquired[conn] - start)

        class Measured(FinancialExecution):
            @asynccontextmanager
            async def _transaction(
                self,
            ) -> AsyncGenerator[tuple[AsyncConnection, execution.Target | None, datetime]]:
                async with super()._transaction() as tx:
                    yield tx
                # Include client receipt of COMMIT as a conservative bound on held time.
                times["lock_held"].append(perf_counter() - acquired.pop(tx[0]))

        async def timed(worker: FinancialExecution, candidate: Candidate) -> Send | None:
            w = Measured(worker.engine, worker.job, worker.settings, worker.fake)
            start = perf_counter()
            send = await w.authorize(candidate, demo.runtime)
            times["wall"].append(perf_counter() - start)
            return send

        rows = await asyncio.gather(a.candidate(), b.candidate())
        assert isinstance(rows[0], Candidate) and isinstance(rows[1], Candidate)
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            assert tuple(
                (
                    await conn.execute(
                        text("""
                SELECT count(*),sum(r.attempts) FROM results r JOIN experiment_cells c ON
                (r.org_id,r.cell_id)=(c.org_id,c.id) WHERE r.org_id=:org AND c.experiment_id=:eid
            """),
                        {"org": demo.org, "eid": uuid.UUID(demo.body["id"])},
                    )
                ).one()
            ) == (20_000, 0 if phase == "first" else 19_999)
        with monkeypatch.context() as patch:
            patch.setattr(execution, "lock_org", measured_lock)
            return list(await asyncio.gather(timed(a, rows[0]), timed(b, rows[1])))

    async def start_probe(a: FinancialExecution, b: FinancialExecution) -> None:
        # Seed the other two pending sets as after a clean shutdown before first dispatch.
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("""
                INSERT INTO results(org_id,cell_id,dataset_id,item_idx,status)
                SELECT c.org_id,c.id,e.dataset_id,idx,'pending' FROM experiment_cells c
                JOIN experiments e ON (c.org_id,c.experiment_id)=(e.org_id,e.id)
                CROSS JOIN generate_series(0,4999) idx
                WHERE c.org_id=:org AND c.status='queued' AND c.experiment_id=:eid
            """),
                {"org": demo.org, "eid": uuid.UUID(demo.body["id"])},
            )
        assert all(await race(a, b, "first"))

    for _ in range(REPEATS):
        demo.body["id"] = str(uuid.uuid4())
        await demo.launch()
        a, b = await last_slot(demo, start_probe)
        sends = await race(a, b, "last")
        assert sum(bool(s) for s in sends) == 1
        await (a if sends[0] else b).requeue()
        worker = await demo.take()
        await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
        assert (await demo.client.delete(demo.experiment, headers=demo.headers)).status_code == 204
    assert demo.methods == ["GET"]
    for phase, metrics in timings.items():
        for name, values in metrics.items():
            value = report(f"authorize 4x5000 {phase} {name}", values, per_sample=2)
            assert value < demo.settings.job_heartbeat_seconds / 10


@pytest.mark.parametrize("demo", [{"rows": 5000}], indirect=True)
async def test_two_live_jobs(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    await fund(demo)
    await estimate_matrix(demo, await configure_matrix(demo, monkeypatch))
    await demo.launch()
    workers = [await demo.take(), await demo.take()]
    for w in workers:
        assert await w.initialize()
    interval = demo.settings.job_heartbeat_seconds
    assert interval == 30 and demo.settings.job_lease_seconds == 90
    done = asyncio.Event()
    calls = [0, 0]
    elapsed: list[float] = []

    async def pulse() -> None:
        for _ in range(3):
            await asyncio.sleep(interval)
            start = perf_counter()
            assert all(
                await asyncio.gather(
                    *(queue.heartbeat(demo.worker, w.job, demo.settings) for w in workers)
                )
            )
            elapsed.append(perf_counter() - start)
            assert not await queue.claim(demo.worker, demo.settings)
        done.set()

    async def load(i: int, w: FinancialExecution) -> None:
        while not done.is_set():
            row = await w.candidate()
            assert isinstance(row, Candidate)
            send = await w.authorize(row, demo.runtime)
            assert send
            await deliver(demo, w, send)
            calls[i] += 1
            # Keep both jobs active for the whole observation even on a fast native server.
            await asyncio.sleep(0.02)

    async with asyncio.TaskGroup() as group:
        group.create_task(pulse())
        for i, w in enumerate(workers):
            group.create_task(load(i, w))
    assert min(calls) > 0 and sum(calls) == demo.methods.count("POST")
    async with demo.worker.connect() as conn:
        assert (
            await conn.scalar(
                text("""
          SELECT count(*) FROM job_queue WHERE org_id=:org AND claim_token=1
           AND state='running' AND lease_until>clock_timestamp() AND attempts=0
        """),
                {"org": demo.org},
            )
            == 2
        )
    print(
        f"heartbeat intervals=3 seconds={interval} renewed=6 takeover=0 "
        f"calls={calls} max_pair_ms={max(elapsed) * 1000:.3f}"
    )
