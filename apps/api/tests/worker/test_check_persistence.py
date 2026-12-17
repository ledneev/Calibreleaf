"""Full-output evaluation, real transactions, ambiguous COMMITs and recovery."""

import asyncio
import uuid
from dataclasses import replace
from decimal import Decimal
from typing import Any

import anyio
import httpx2
import pytest
from alembic import command
from alembic.config import Config
from financial_support import Demo, estimate_matrix, expire, next_send
from financial_support import demo as demo
from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker
from test_groq_completion import response_data

from benchpress_api.providers.base import CompletionResult, ProviderFailure
from benchpress_api.run_settings import RunSettings
from benchpress_worker import evaluation, settlement
from benchpress_worker.execution import AuthorizedCall, LeaseLost
from benchpress_worker.fake import Answer, Call
from benchpress_worker.financial import Send
from benchpress_worker.runner import execute

from worker_support import result_rows, set_lease, take
from world import SET_ORG, World, seed_run

pytestmark = pytest.mark.anyio
Sessions = async_sessionmaker[AsyncSession]


async def checked(demo: Demo) -> None:
    await estimate_matrix(
        demo,
        {
            "dataset_id": demo.body["dataset_id"],
            "models": [{"provider": "groq", "model": demo.body["model"]}],
            "prompt_version_ids": [demo.body["prompt_version_id"]],
            "max_output_tokens": demo.body["max_output_tokens"],
            "checks": [
                {"kind": "json_valid"},
                {"kind": "json_schema", "schema_text": '{"type":"object"}'},
            ],
        },
    )
    await demo.launch()


async def persisted(engine: AsyncEngine, org: uuid.UUID) -> list[tuple[Any, ...]]:
    async with engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(org)})
        return [
            tuple(row)
            for row in await conn.execute(
                text("""
              SELECT r.item_idx,cr.position,cr.generation,cr.passed,cr.detail_code
              FROM results r JOIN check_results cr ON (cr.org_id,cr.result_id)=(r.org_id,r.id)
              WHERE r.org_id=:org ORDER BY r.item_idx,cr.position"""),
                {"org": org},
            )
        ]


def lost_ack() -> DBAPIError:
    return DBAPIError(None, None, ConnectionError("synthetic"), connection_invalidated=True)


async def test_fake_evaluates_full_token_limited_echo_without_sending_expected(
    world: World, app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    run = await seed_run(
        app_sessions,
        world.org_a,
        world.alice,
        items=2,
        user_template="tail q0",
        checks=({"kind": "contains", "expected_column": "q"},),
    )
    worker = await take(worker_engine, RunSettings(stored_output_max_bytes=6))
    invoked = 0

    async def invoke(call: Call) -> Answer:
        nonlocal invoked
        assert not call.item
        invoked += 1
        return await worker.fake(call)

    await execute(worker, asyncio.Event(), invoke)
    assert invoked == 2
    assert await result_rows(worker_engine, run) == [
        (0, "succeeded", 1, "echo: "),
        (1, "succeeded", 1, "echo: "),
    ]
    assert await persisted(worker_engine, run.org_id) == [
        (0, 1, 1, True, None),
        (1, 1, 1, False, "not_contained"),
    ]


@pytest.mark.parametrize("committed", [False, True])
async def test_priced_commit_ack_uses_the_same_evaluation(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, committed: bool
) -> None:
    demo.settings.stored_output_max_bytes = 8
    demo.reply.append(httpx2.Response(200, json=response_data(content='{"a":"YES"}')))
    await checked(demo)
    worker = await demo.take()
    record = worker.record_outcome
    calls: list[int] = []
    evaluations: list[bool] = []
    original = evaluation.Evaluator.evaluate

    def observe(*args: Any, **kwargs: Any) -> tuple[evaluation.Verdict, ...]:
        evaluations.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(evaluation.Evaluator, "evaluate", observe)

    async def lose(send: Send, outcome: CompletionResult | ProviderFailure, latency: int) -> None:
        calls.append(latency)
        if committed or len(calls) > 1:
            await record(send, outcome, latency)
        if len(calls) == 1:
            raise lost_ack()

    monkeypatch.setattr(worker, "record_outcome", lose)
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
    assert calls == [calls[0]] * (1 if committed else 2)
    assert evaluations == [True]
    assert demo.methods == ["GET", "POST"]
    assert await persisted(demo.worker, demo.org) == [(0, 1, 1, True, None), (0, 2, 1, True, None)]
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        assert (
            await conn.execute(text("select output_text,output_truncated,status from results"))
        ).one() == ('{"a":"YE', True, "succeeded")
    assert [r[2] for r in await demo.ledger() if r[0] == "actual"] == [Decimal("0.000001725")]


@pytest.mark.parametrize("committed", [False, True])
async def test_fake_commit_ack_with_and_without_a_durable_answer(
    world: World,
    app_sessions: Sessions,
    worker_engine: AsyncEngine,
    committed: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = await seed_run(
        app_sessions, world.org_a, world.alice, items=2, checks=({"kind": "json_valid"},)
    )
    settings = RunSettings()
    worker = await take(worker_engine, settings)
    record = worker.record
    calls = 0
    evaluations = 0
    original = evaluation.Evaluator.evaluate

    def observe(*args: Any, **kwargs: Any) -> tuple[evaluation.Verdict, ...]:
        nonlocal evaluations
        evaluations += 1
        return original(*args, **kwargs)

    async def lose(call: AuthorizedCall, answer: Answer | None, latency_ms: int) -> None:
        nonlocal calls
        calls += 1
        if committed or calls > 1:
            await record(call, answer, latency_ms)
        if calls == 1:
            raise lost_ack()

    monkeypatch.setattr(worker, "record", lose)
    monkeypatch.setattr(evaluation.Evaluator, "evaluate", observe)
    await execute(worker, asyncio.Event(), worker.fake)
    if not committed:
        assert calls == 1
        async with worker_engine.begin() as conn:
            await set_lease(conn, run, -1)
        new = await take(worker_engine, settings)
        await execute(new, asyncio.Event(), new.fake)
    assert evaluations == 2
    assert [r[1] for r in await result_rows(worker_engine, run)] == [
        "succeeded" if committed else "unknown",
        "succeeded",
    ]
    assert await persisted(worker_engine, run.org_id) == [
        (i, 1, 1, False, "json_invalid") for i in range(0 if committed else 1, 2)
    ]


async def test_evaluator_defect_never_changes_billing_or_retries(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    await checked(demo)

    def fault(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("private content")

    monkeypatch.setattr(evaluation.Evaluator, "evaluate", fault)
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
    assert await persisted(demo.worker, demo.org) == [
        (0, i, 1, None, "evaluator_error") for i in (1, 2)
    ]
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        assert (
            await conn.execute(text("SELECT status,attempts,cost_basis FROM results"))
        ).one() == ("succeeded", 1, "measured")
    assert sorted(r[0] for r in await demo.ledger()) == ["actual", "pool_set", "release", "reserve"]
    assert demo.methods == ["GET", "POST"]


async def test_rejected_last_evaluation_rolls_back_the_success_and_batch(demo: Demo) -> None:
    await checked(demo)
    worker = await demo.take()
    assert await worker.initialize()
    send = await next_send(demo, worker)
    outcome = await demo.runtime.adapter.complete(send.row.request, send.secret)
    assert isinstance(outcome, CompletionResult)
    invalid = replace(send, verdicts=(evaluation.PASS, evaluation.Verdict(True, "empty_output")))
    with pytest.raises(IntegrityError, match="ck_check_results_detail"):
        await worker.record_outcome(invalid, outcome, 9)
    assert await persisted(demo.worker, demo.org) == []
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        assert (
            await conn.execute(text("select status,attempts,output_text from results"))
        ).one() == ("running", 1, None)
    assert sorted(r[0] for r in await demo.ledger()) == ["pool_set", "reserve"]
    await expire(demo, worker.job.id)
    nxt = await demo.take()
    await execute(nxt, asyncio.Event(), nxt.fake, demo.runtime)
    assert await persisted(demo.worker, demo.org) == []
    assert [r[3] for r in await demo.ledger() if r[0] == "actual"] == ["estimated"]
    assert demo.methods == ["GET", "POST"]


async def test_rollback_of_a_complete_response_is_atomic_and_stale_callback_loses(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    await checked(demo)
    worker = await demo.take()
    assert await worker.initialize()
    close = settlement.close

    class Fault(Exception):
        pass

    async def interrupted(conn: AsyncConnection, *args: Any) -> None:
        await close(conn, *args)
        assert await conn.scalar(text("select count(*) from check_results")) == 2
        assert (
            await conn.scalar(text("select count(*) from budget_ledger where kind='actual'")) == 1
        )
        assert await persisted(demo.worker, demo.org) == []
        raise Fault

    with monkeypatch.context() as context:
        context.setattr(settlement, "close", interrupted)
        with pytest.raises(Fault):
            await worker.run_priced(asyncio.Event(), demo.runtime)
    assert await persisted(demo.worker, demo.org) == []
    assert sorted(r[0] for r in await demo.ledger()) == ["pool_set", "reserve"]
    await expire(demo, worker.job.id)
    nxt = await demo.take()
    await execute(nxt, asyncio.Event(), nxt.fake, demo.runtime)
    assert await persisted(demo.worker, demo.org) == []
    assert [r[3] for r in await demo.ledger() if r[0] == "actual"] == ["estimated"]
    assert demo.methods == ["GET", "POST"]


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_live_priced_claim_cannot_append_after_a_successful_commit(
    demo: Demo, alembic_config: Config
) -> None:
    await checked(demo)
    worker = await demo.take()
    assert await worker.initialize()
    send = await next_send(demo, worker)
    row = send.row
    args = dict(org=demo.org, exp=uuid.UUID(demo.body["id"]), rid=row.id)
    append = text("""INSERT INTO check_results(org_id,experiment_id,result_id,position,
                generation,passed,detail_code) VALUES(:org,:exp,:rid,:i,1,true,NULL)""")

    async def context(conn: AsyncConnection, token: int) -> None:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text("""select set_config('app.claim_id',:job,true),
                         set_config('app.claim_token',:generation,true)"""),
            {"job": str(worker.job.id), "generation": str(token)},
        )

    for n in (0, 1):
        with pytest.raises(IntegrityError, match="incomplete check results"):
            async with demo.worker.begin() as conn:
                await context(conn, worker.job.token)
                assert (
                    await conn.execute(
                        text("update results set status='succeeded' where org_id=:org and id=:rid"),
                        args,
                    )
                ).rowcount == 1
                if n:
                    await conn.execute(append, args | dict(i=1))
    # K verdicts alone cannot turn an authorization into a successful priced response.
    for values in (
        "output_text='{}'",
        "output_text='{}',cost_basis='zero',cost_usd=0",
        "output_text='{}',cost_basis='estimated',cost_usd=row_estimate_usd",
        "output_text='{}',cost_basis='measured',cost_usd=0,input_tokens=0,output_tokens=0",
    ):
        with pytest.raises(IntegrityError, match="incomplete checked success"):
            async with demo.worker.begin() as conn:
                await context(conn, worker.job.token)
                update = (
                    f"UPDATE results SET status='succeeded',{values} WHERE org_id=:org AND id=:rid"
                )
                assert (await conn.execute(text(update), args)).rowcount == 1
                await conn.execute(append, [args | dict(i=1), args | dict(i=2)])
                assert await conn.scalar(text("select count(*) from check_results")) == 2

    demo.reply.append(httpx2.Response(200, json=response_data(content="{}")))
    outcome = await demo.runtime.adapter.complete(row.request, send.secret)
    assert isinstance(outcome, CompletionResult)
    send = replace(send, verdicts=await worker.evaluate(row.expected, outcome.text, False))
    await worker.record_outcome(send, outcome, 9)
    assert await worker.receipt(send, outcome)
    with pytest.raises(RuntimeError, match="Evaluation receipt"):
        await worker.receipt(replace(send, verdicts=(evaluation.ERROR,) * 2), outcome)
    await expire(demo, worker.job.id)
    new = await demo.take()
    assert new.job.takeover and await new.initialize()
    with pytest.raises(LeaseLost):
        await worker.record_outcome(send, outcome, 9)
    async with demo.worker.begin() as conn:
        await context(conn, new.job.token)
        for i, reason in (
            (1, "pk_check_results"),
            (3, "fk_check_results_org_id_experiment_checks"),
        ):
            with pytest.raises(IntegrityError, match=reason):
                async with conn.begin_nested():
                    await conn.execute(append, args | dict(i=i))
        assert (
            await conn.execute(
                text(
                    "update results set attempts=2,output_text='wrong' "
                    "where org_id=:org and id=:rid"
                ),
                args,
            )
        ).rowcount == 0
        with pytest.raises(ProgrammingError, match="permission denied"):
            async with conn.begin_nested():
                await conn.execute(
                    text("update check_results set passed=false where result_id=:rid"), args
                )
    # After the last record closes this job the next poll observes the lost fence.
    with pytest.raises(LeaseLost):
        await new.run_priced(asyncio.Event(), demo.runtime)
    assert demo.methods == ["GET", "POST", "POST"]
    assert [r[3] for r in await persisted(demo.worker, demo.org)] == [True, True, False, False]
    ledger = await demo.ledger()
    assert [r[0] for r in ledger].count("actual") == 2
    try:
        with pytest.raises(IntegrityError, match="require_no_checks"):
            await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0014")
        assert len(await persisted(demo.worker, demo.org)) == 4
        assert (await demo.client.delete(demo.experiment, headers=demo.headers)).status_code == 204
        assert await persisted(demo.worker, demo.org) == []
        await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0014")
        assert await demo.ledger() == ledger
    finally:
        await anyio.to_thread.run_sync(command.upgrade, alembic_config, "head")


@pytest.mark.parametrize("checked_run", [True, False])
@pytest.mark.parametrize("timed_out", [True, False])
async def test_fake_expiry_during_record_rolls_back(
    world: World,
    app_sessions: Sessions,
    worker_engine: AsyncEngine,
    checked_run: bool,
    timed_out: bool,
) -> None:
    run = await seed_run(
        app_sessions,
        world.org_a,
        world.alice,
        items=1,
        checks=({"kind": "json_valid"},) if checked_run else (),
    )
    worker = await take(worker_engine, RunSettings())
    assert await worker.initialize()
    call = await worker.next_call()
    assert call
    answer = None if timed_out else await worker.fake(call.input)
    hit = False

    def delay(conn: Connection, cursor: object, stmt: str, *args: Any) -> None:
        nonlocal hit
        after = "INSERT INTO check_results" if checked_run and not timed_out else "UPDATE results"
        if stmt.startswith(after) and not hit:
            hit = True
            conn.execute(
                text("UPDATE job_queue SET lease_until=clock_timestamp() WHERE id=:job"),
                {"job": run.job},
            )

    event.listen(worker_engine.sync_engine, "after_cursor_execute", delay)
    try:
        with pytest.raises(LeaseLost):
            await worker.finish_fake(call, answer, 1)
    finally:
        event.remove(worker_engine.sync_engine, "after_cursor_execute", delay)
    assert hit and (await result_rows(worker_engine, run)) == [(0, "running", 1, None)]
    assert await persisted(worker_engine, run.org_id) == []


@pytest.mark.parametrize("changed", ["answer", "verdict"])
async def test_fake_receipt_must_match_the_answer_and_every_check(
    world: World,
    app_sessions: Sessions,
    worker_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    changed: str,
) -> None:
    run = await seed_run(app_sessions, world.org_a, world.alice, checks=({"kind": "json_valid"},))
    worker = await take(worker_engine, RunSettings())
    assert await worker.initialize()
    call = await worker.next_call()
    assert call
    answer = await worker.fake(call.input)
    record = worker.record

    async def lose(original: AuthorizedCall, result: Answer | None, latency: int) -> None:
        assert result and original.verdicts == (evaluation.Verdict(False, "json_invalid"),)
        if changed == "answer":
            result = replace(result, text="different answer")
        else:
            original = replace(original, verdicts=(evaluation.ERROR,))
        await record(original, result, latency)
        raise lost_ack()

    monkeypatch.setattr(worker, "record", lose)
    error = "Fake receipt differs" if changed == "answer" else "Evaluation receipt differs"
    with pytest.raises(RuntimeError, match=error):
        await worker.finish_fake(call, answer, 17)
    assert len(await persisted(worker_engine, run.org_id)) == 1
    assert (await result_rows(worker_engine, run))[1][1] == "pending"
