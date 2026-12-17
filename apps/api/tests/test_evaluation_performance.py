"""Opt-in PR-5b measurements. Use a quiet host, synthetic inputs and real role boundaries."""

import asyncio
import json
import math
import os
import tracemalloc
import uuid
from collections.abc import Callable, Mapping
from time import perf_counter, process_time
from typing import Any, cast

import httpx2
import pytest
import test_matrix_performance as perf
from fastapi import FastAPI
from financial_support import Demo, configure_matrix, estimate_matrix
from financial_support import demo as demo
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from test_experiment_checks import ALL, ROW, A, data
from test_groq_completion import response_data

from benchpress_api.db import create_engine, lock_org
from benchpress_api.providers.groq import RESPONSE_MAX_BYTES
from benchpress_api.routers import budget
from benchpress_api.services.checks import (
    WEIGHT_PRODUCT,
    ColumnCheck,
    Profile,
    SchemaCheck,
    Specs,
    ValidCheck,
    parse_json,
)
from benchpress_api.settings import Settings
from benchpress_worker import evaluation, queue
from benchpress_worker.execution import Execution
from benchpress_worker.financial import Candidate
from benchpress_worker.runner import execute

from world import SET_ORG

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        os.getenv("BENCHPRESS_TEST_MATRIX_PERF") != "1",
        reason="dedicated PR-5b performance gate",
    ),
]


def schema(obj: object) -> SchemaCheck:
    return SchemaCheck(kind="json_schema", schema_text=json.dumps(obj, separators=(",", ":")))


def stress() -> Specs:
    return (
        ColumnCheck(kind="exact", expected_column="answer"),
        schema({"items": {"enum": list(range(128))}}),
        schema({"required": [str(i) for i in range(2400)]}),
        schema({"items": {"type": "number"}}),
    )


def cases() -> dict[str, str]:
    specs = stress()
    answers: dict[str, str] = {}
    for i, name in enumerate(("enum_items", "required", "weight"), 1):
        spec = specs[i]
        assert isinstance(spec, SchemaCheck)
        raw = spec.schema_text
        weight = parse_json(raw, 10)[1]
        # All elements satisfy the last alternative. For required, objects have
        # weight 1 + 2 * len(keys) and key tests run through the first absent key.
        count = WEIGHT_PRODUCT // weight - 1
        for extra in (0, 1):
            n = count + extra
            if name == "required":
                obj = {str(j): 0 for j in range(count // 2 + extra)}
            else:
                obj = [127 if name == "enum_items" else 0] * n
            value = json.dumps(obj, separators=(",", ":"))
            assert (parse_json(value, 64)[1] * weight > WEIGHT_PRODUCT) == bool(extra)
            answers[name + ("_over" if extra else "")] = value
    token = "a" + "\u0315" * 128 + "\u0300" * 128
    combining = token * ((RESPONSE_MAX_BYTES - 1024) // len(token.encode()))
    answers["combining"] = combining
    answers["combining_over"] = combining + "\u0300"
    answers["json_bytes"] = ('{"a":' + "[" * 63 + "0" + "]" * 63 + "}").ljust(65536)
    answers["json_bytes_over"] = answers["json_bytes"] + " "
    answers["json_depth_over"] = "[" * 65 + "0" + "]" * 65
    answers["numbers"] = "[" + ",".join(["1e1000"] * 9000) + "]"
    return answers


def stats(label: str, values: list[float]) -> float:
    ordered = sorted(values)
    assert ordered
    p50 = ordered[math.ceil(0.5 * len(ordered)) - 1]
    p95 = ordered[math.ceil(0.95 * len(ordered)) - 1]
    print(
        f"{label} n={len(values)} p50_ms={p50 * 1000:.4f} p95_ms={p95 * 1000:.4f} "
        f"max_ms={max(ordered) * 1000:.4f}",
        flush=True,
    )
    return p95


def measure(label: str, call: Callable[[], object]) -> float:
    for _ in range(perf.WARM):
        call()
    elapsed: list[float] = []
    cpu: list[float] = []
    for _ in range(perf.SAMPLES):
        start = perf_counter()
        call()
        elapsed.append(perf_counter() - start)
    # Batch short calls to avoid quantization of process_time on Windows.
    batch = max(1, math.ceil(0.035 / max(max(elapsed), 0.000001)))
    for _ in range(perf.SAMPLES):
        start_cpu = process_time()
        for _ in range(batch):
            call()
        cpu.append((process_time() - start_cpu) / batch)
    # Trace separately to avoid inflating wall time or CPU.
    peaks: list[int] = []
    for _ in range(3):
        tracemalloc.start()
        try:
            call()
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
    print(f"{label} allocation_peak_bytes={max(peaks)} memory_samples=3", flush=True)
    stats(f"{label} cpu_per_call batch={batch}", cpu)
    return stats(f"{label} wall", elapsed)


def test_profile_v1_cpu_and_memory() -> None:
    ordinary = (
        ColumnCheck(kind="exact", expected_column="answer"),
        ColumnCheck(kind="contains", expected_column="needle"),
        ValidCheck(kind="json_valid"),
        schema({"const": {"a": "YES"}}),
    )
    for name, specs in (("normal", ordinary), ("stress", stress())):
        profile = Profile()

        def compile_set(s: Specs = specs, p: Profile = profile) -> evaluation.Evaluator:
            ev = evaluation.compile_checks(s, p)
            for spec, compiled in zip(s, ev.schemas, strict=True):
                assert bool(compiled) == isinstance(spec, SchemaCheck)
            return ev

        ev = compile_set()
        measure(f"compile {name}", compile_set)
        if name == "normal":
            assert ev.evaluate(ROW, A) == (evaluation.PASS,) * 4

            def standard(e: evaluation.Evaluator = ev) -> object:
                return e.evaluate(ROW, A)

            assert measure("evaluate normal", standard) <= 0.05
            continue
        for case, answer in cases().items():
            verdicts = ev.evaluate(ROW, answer)
            assert len(verdicts) == 4 and evaluation.ERROR not in verdicts
            for i, branch in enumerate(("combining", "enum_items", "required", "weight")):
                if case == branch or case == branch + "_over":
                    assert (verdicts[i] == evaluation.LIMIT) == case.endswith("_over")
            if case.startswith("json_"):
                wanted = {
                    "json_depth_over": "json_invalid",
                    "json_bytes_over": "json_too_large",
                    "json_bytes": None,
                }
                assert verdicts[1].detail_code == wanted[case]

            def run(e: evaluation.Evaluator = ev, value: str = answer) -> object:
                return e.evaluate(ROW, value)

            measure(f"evaluate {case} bytes={len(answer.encode())}", run)


@pytest.mark.parametrize("kind", ["unchecked", "ordinary", "schemas"])
async def test_checked_admission(demo: Demo, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    await perf.fund(demo)
    selection = await configure_matrix(demo, monkeypatch)
    selection["dataset_id"] = await data(demo, [ROW] * 5000)
    if kind == "ordinary":
        selection["checks"] = ALL
    if kind == "schemas":
        selection["checks"] = [spec.model_dump() for spec in stress()]
    held: list[float] = []
    launch: list[float] = []
    estimate: list[float] = []

    async def lock(session: AsyncSession, org: uuid.UUID) -> None:
        await lock_org(session, org)
        start = perf_counter()

        def committed(_: object) -> None:
            held.append(perf_counter() - start)

        event.listen(session.sync_session, "after_commit", committed, once=True)

    for _ in range(perf.REPEATS):
        demo.body["id"] = str(uuid.uuid4())
        start = perf_counter()
        quote = await estimate_matrix(demo, selection)
        estimate.append(perf_counter() - start)
        assert quote["base_calls"] == quote["max_calls"] == 20_000
        with monkeypatch.context() as patch:
            patch.setattr(budget, "lock_org", lock)
            start = perf_counter()
            run = await demo.launch()
            launch.append(perf_counter() - start)
        assert run["total"] == 20_000 and run["open_reservations"] == 4
        assert len(run["checks"]) == (0 if kind == "unchecked" else 4)
        stop = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
        assert stop.json()["open_reservations"] == 0 and stop.json()["unstarted_rows"] == 20_000
        assert (await demo.client.delete(demo.experiment, headers=demo.headers)).status_code == 204
    perf.report(f"{kind} 4x5000 launch lock held", held)
    ep = perf.report(f"{kind} 4x5000 estimate", estimate)
    lp = perf.report(f"{kind} 4x5000 launch", launch)
    assert max(estimate + launch) < 15 and max(ep, lp) <= 10
    assert demo.methods == ["GET"]


async def test_checked_two_live_jobs(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    await perf.fund(demo)
    selection = await configure_matrix(demo, monkeypatch)
    selection["dataset_id"] = await data(demo, [ROW] * 5000)
    selection["checks"] = [spec.model_dump() for spec in stress()]
    await estimate_matrix(demo, selection)
    await demo.launch()
    workers = [await demo.take(), await demo.take()]
    interval = demo.settings.job_heartbeat_seconds
    assert interval == 30 and demo.settings.job_lease_seconds == 90
    answers = cases()
    ids = {value: label for label, value in answers.items()}
    latencies = {name: list[float]() for name in answers}
    order = list(answers.values())
    elapsed: list[float] = []
    lags: list[float] = []
    count = 0
    original = Execution.evaluate

    async def timed(
        worker: Execution, expected: Mapping[str, object], text: str, truncated: bool
    ) -> tuple[evaluation.Verdict, ...]:
        start = perf_counter()
        outcomes = await original(worker, expected, text, truncated)
        latencies[ids[text]].append(perf_counter() - start)
        assert len(outcomes) == 4 and evaluation.ERROR not in outcomes
        return outcomes

    monkeypatch.setattr(Execution, "evaluate", timed)

    async def reply(_: httpx2.Request) -> httpx2.Response:
        nonlocal count
        content = order[count % len(order)]
        count += 1
        response = httpx2.Response(200, json=response_data(content=content))
        assert len(response.content) <= RESPONSE_MAX_BYTES
        return response

    demo.reply.extend([reply] * 10000)
    stop = asyncio.Event()

    async def pulse() -> None:
        for _ in range(3):
            due = perf_counter() + interval
            await asyncio.sleep(interval)
            start = perf_counter()
            lags.append(start - due)
            assert all(
                await asyncio.gather(
                    *(queue.heartbeat(demo.worker, w.job, demo.settings) for w in workers)
                )
            )
            elapsed.append(perf_counter() - start)
            assert not await queue.claim(demo.worker, demo.settings)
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
        stop.set()

    async with asyncio.TaskGroup() as group:
        group.create_task(pulse())
        for w in workers:
            group.create_task(execute(w, stop, w.fake, demo.runtime))
    for label, values in latencies.items():
        stats(f"live {label}", values)
    assert sum(map(len, latencies.values())) == count == demo.methods.count("POST")
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        result = (
            await conn.execute(
                text("""
            SELECT cell_id,count(*) AS successes FROM results
            WHERE org_id=:org AND status='succeeded' GROUP BY cell_id
        """),
                {"org": demo.org},
            )
        ).all()
        assert len(result) == 2 and sum(r.successes for r in result) == count
        assert await conn.scalar(text("select count(*) from check_results")) == 4 * count
    stats("heartbeat pair", elapsed)
    stats("heartbeat wake lag", lags)
    print(
        f"intervals=3 seconds={interval} renewed=6 takeover=0 calls={count} "
        f"per_job={[r.successes for r in result]} outcomes={4 * count}",
        flush=True,
    )


async def fill_results(demo: Demo) -> dict[str, int]:
    """Synthetic bulk fixture, with real claims, transitions, FK, policies and close."""
    passed: dict[str, int] = {}
    for cutoff in (3000, 2500, 2000, 1500):
        w = await demo.take()
        assert await w.initialize()
        candidate = await w.candidate()
        assert isinstance(candidate, Candidate)
        passed[str(w.job.cell_id)] = cutoff
        args = dict(
            org=demo.org,
            cell=w.job.cell_id,
            job=str(w.job.id),
            token=str(w.job.token),
            eid=uuid.UUID(demo.body["id"]),
            cutoff=cutoff,
            tokens=candidate.input_tokens,
            estimate=candidate.estimate,
        )
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("""
                SELECT set_config('app.claim_id',:job,true),
                       set_config('app.claim_token',:token,true)
            """),
                args,
            )
            # Keep the one-running-row index live. Avoid 40,000 client round trips
            # by applying the two transitions in order for each row under our claim.
            await conn.execute(
                text("""
                SELECT set_config('app.fixture_tokens', CAST(:tokens AS integer)::text, true),
                       set_config('app.fixture_amount', CAST(:estimate AS numeric)::text, true)
            """),
                args,
            )
            await conn.execute(
                text("""
                DO $$
                DECLARE row_key record;
                BEGIN
                    FOR row_key IN
                        SELECT r.org_id,r.id FROM results r JOIN job_queue j
                        ON (j.org_id,j.cell_id)=(r.org_id,r.cell_id)
                        WHERE j.id=current_setting('app.claim_id')::uuid
                          AND r.org_id=current_setting('app.org_id')::uuid AND r.status='pending'
                    LOOP
                        UPDATE results SET status='running',attempts=1,
                            estimated_input_tokens=current_setting('app.fixture_tokens')::integer,
                            row_estimate_usd=current_setting('app.fixture_amount')::numeric
                        WHERE (org_id,id)=(row_key.org_id,row_key.id) AND status='pending';
                        UPDATE results SET status='succeeded', input_tokens=8,output_tokens=4,
                            cost_basis='measured',cost_usd=0.000016,output_text='fixture'
                        WHERE (org_id,id)=(row_key.org_id,row_key.id) AND status='running';
                    END LOOP;
                END $$
            """)
            )
            for statement, n in [
                (
                    """INSERT INTO check_results(org_id,experiment_id,result_id,position,
                        generation,passed,detail_code)
                    SELECT org_id,:eid,id,pos,attempts,(item_idx<:cutoff OR pos<>1),
                        CASE WHEN item_idx>=:cutoff AND pos=1 THEN 'exact_mismatch' END
                    FROM results CROSS JOIN generate_series(1,4) pos
                    WHERE org_id=:org AND cell_id=:cell AND status='succeeded'""",
                    20000,
                ),
                (
                    """INSERT INTO budget_ledger(org_id,kind,amount_usd,reservation_id,
                        experiment_id,cell_id,result_id,generation,result_status,basis,
                        input_tokens,output_tokens)
                    SELECT r.org_id,'actual',r.cost_usd,c.reservation_id,c.experiment_id,r.cell_id,
                        r.id,1,r.status,r.cost_basis,8,4 FROM results r JOIN experiment_cells c
                        ON (c.org_id,c.id)=(r.org_id,r.cell_id) WHERE r.org_id=:org AND c.id=:cell
                    """,
                    5000,
                ),
            ]:
                assert (await conn.execute(text(statement), args)).rowcount == n
        assert await w.candidate() is None
    return passed


async def test_checked_results_plan(
    demo: Demo, app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await perf.fund(demo)
    selection = await configure_matrix(demo, monkeypatch)
    selection["dataset_id"] = await data(demo, [ROW] * 5000)
    selection["checks"] = ALL
    await estimate_matrix(demo, selection)
    await demo.launch()
    passed = await fill_results(demo)
    assert len(passed) == 4
    owner = create_engine(settings.migrations_database_url.get_secret_value())
    try:
        async with owner.begin() as conn:
            await conn.execute(
                text("""
                ANALYZE experiments,experiment_cells,datasets,results,budget_ledger,
                        experiment_checks,check_results
            """)
            )
    finally:
        await owner.dispose()
    factory = cast(async_sessionmaker[AsyncSession], app.state.session_factory)
    async with factory() as db, db.begin():
        await db.execute(SET_ORG, {"v": str(demo.org)})
        conn = await db.connection()
        await perf.role(conn, "benchpress_app")
        for table, count in (
            ("results", 20_000),
            ("experiment_checks", 4),
            ("check_results", 80_000),
        ):
            assert (
                await db.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE org_id=:org"), {"org": demo.org}
                )
                == count
            )
            size = await db.scalar(text(f"SELECT pg_total_relation_size('{table}')"))
            print(f"post_analysis table={table} rows={count} total_bytes={size}")
        engine = cast(AsyncEngine, db.bind)
        captured: list[tuple[str, tuple[Any, ...]]] = []

        def capture(
            _: Any, _cursor: Any, sql: str, values: tuple[Any, ...], _ctx: Any, _multi: bool
        ) -> None:
            if "FROM check_results cr" in sql:
                captured.append((sql, values))

        for offset in (0, 4900):
            elapsed: list[float] = []
            target = next(iter(passed))
            endpoint = demo.experiment + f"/results?limit=100&offset={offset}&cell_id={target}"
            event.listen(engine.sync_engine, "before_cursor_execute", capture)
            try:
                for _ in range(perf.REPEATS):
                    captured.clear()
                    start = perf_counter()
                    response = await demo.client.get(endpoint)
                    elapsed.append(perf_counter() - start)
                    assert response.status_code == 200 and len(captured) == 1
                    page = response.json()
                    assert len(page["items"]) == 100 and page["selected_cell_id"] == target
                    assert all(
                        len(item["check_results"]) == 4
                        and item["evaluation_state"] == ("passed" if not offset else "failed")
                        for item in page["items"]
                    )
                    run = page["experiment"]
                    assert run["status"] == "completed" and run["open_reservations"] == 0
                    assert {c["id"]: c["quality"]["passed"] for c in run["cells"]} == passed
                    assert all(c["quality"]["evaluated"] == 5000 for c in run["cells"])
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", capture)
            sql, params = captured[0]
            plan = (
                await conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
            ).scalar_one()
            nodes = perf.plan_summary(plan[0]["Plan"])
            print(f"results plan offset={offset} " + json.dumps(nodes, separators=(",", ":")))
            assert perf.report(f"FastAPI Results 20000/80000 offset={offset}", elapsed) < 2
    assert demo.methods == ["GET"]
