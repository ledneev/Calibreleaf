"""The offline release gate runs the HTTP API and the worker against PostgreSQL."""

import asyncio
import base64
import logging
import multiprocessing
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from test_groq_completion import response_data

from benchpress_api.db import create_engine, lock_org
from benchpress_api.providers.base import CompletionResult, ProviderFailure
from benchpress_api.providers.groq import open_groq
from benchpress_api.run_settings import RunSettings
from benchpress_api.security.key_cipher import load_key_cipher
from benchpress_api.services import models_catalog
from benchpress_api.services.pricing import Prices, PriceSnapshot
from benchpress_worker.execution import LeaseLost
from benchpress_worker.fake import Fake
from benchpress_worker.financial import Candidate, FinancialExecution, Runtime, Send
from benchpress_worker.queue import Claim, claim
from benchpress_worker.runner import execute

from world import SET_ORG, World, sign_in

pytestmark = pytest.mark.anyio
CANARY = "offline-only-finance-canary-one"


@dataclass
class Demo:
    client: AsyncClient
    org: uuid.UUID
    worker: AsyncEngine
    settings: RunSettings
    runtime: Runtime
    methods: list[str]
    headers: dict[str, str]
    budget_url: str
    url: str
    body: dict[str, Any]
    reply: list[httpx2.Response | Callable[[httpx2.Request], Awaitable[httpx2.Response]]]
    keys: set[str]

    async def launch(self) -> dict[str, Any]:
        response = await self.client.post(self.url, json=self.body, headers=self.headers)
        assert response.status_code == 201, response.text
        return response.json()

    async def history(self) -> dict[str, Any]:
        response = await self.client.get(self.url)
        assert response.status_code == 200, response.text
        assert CANARY not in response.text
        (item,) = response.json()["items"]
        assert item["id"] == self.body["id"]
        return item

    async def take(self) -> FinancialExecution:
        job = await claim(self.worker, self.settings)
        assert job is not None
        return FinancialExecution(self.worker, job, self.settings, Fake("dev", self.settings))

    async def ledger(self) -> list[tuple[Any, ...]]:
        async with self.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(self.org)})
            return [
                tuple(r)
                for r in (
                    await conn.execute(
                        text("""SELECT kind,subtype,amount_usd,basis FROM budget_ledger
                WHERE org_id=:org ORDER BY created_at,kind"""),
                        {"org": self.org},
                    )
                )
            ]

    @property
    def experiment(self) -> str:
        return f"/api/orgs/{self.org}/experiments/{self.body['id']}"


@pytest.fixture
async def demo(
    app: FastAPI,
    everyone: World,
    client: AsyncClient,
    worker_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> AsyncIterator[Demo]:
    snapshot = PriceSnapshot.model_validate_json(
        (Path(__file__).parents[1] / "fixtures/prices-synthetic.json").read_bytes()
    )
    entry = snapshot.models[0].model_copy(update={"rpm": 1000, "rpd": 100_000, "tpm": 100_000})
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: snapshot.model_copy(update={"models": (entry,)}),
    )
    options = getattr(request, "param", {})
    if options.get("dollars"):
        entry = entry.model_copy(
            update={
                "budget_overhead_tokens": 2000,
                "prices": Prices.model_validate(
                    {"input_usd_per_token": "0.001", "output_usd_per_token": "0.001"}
                ),
            }
        )
    settings = RunSettings(groq_launch_enabled=True)
    monkeypatch.setattr(app.state, "run_settings", settings)
    methods: list[str] = []
    reply: list[httpx2.Response | Callable[[httpx2.Request], Awaitable[httpx2.Response]]] = []
    keys = {CANARY}

    async def respond(req: httpx2.Request) -> httpx2.Response:
        assert req.url.host == "api.groq.com" and "cookie" not in req.headers
        assert req.headers["authorization"].removeprefix("Bearer ") in keys
        methods.append(req.method)
        if req.method == "GET":
            return httpx2.Response(200)
        result = reply.pop(0) if reply else httpx2.Response(200, json=response_data())
        return await result(req) if callable(result) else result

    async with open_groq(settings, transport=httpx2.MockTransport(respond)) as adapter:
        monkeypatch.setattr(app.state, "provider_key_checker", adapter)
        runtime = Runtime(adapter, app.state.key_cipher)
        org = everyone.org_a
        prefix = f"/api/orgs/{org}"
        owner = await sign_in(client, "alice@example.com")
        saved = await client.post(
            prefix + "/provider-keys", json={"provider": "groq", "api_key": CANARY}, headers=owner
        )
        assert saved.status_code == 201, saved.text
        settings.groq_free_revisions = frozenset({(org, uuid.UUID(saved.json()["id"]), 1)})
        funded = await client.put(
            prefix + "/budget",
            headers=owner,
            json={
                "operation_id": str(uuid.uuid4()),
                "amount_usd": "10" if options.get("dollars") else "1",
            },
        )
        assert funded.status_code == 200, funded.text
        member = await sign_in(client, "carol@example.com")

        async def create(url: str, data: dict[str, Any]) -> dict[str, Any]:
            result = await client.post(url, headers=member, json=data)
            assert result.status_code == 201, result.text
            return result.json()

        project = await create(prefix + "/projects", {"name": "Offline finance"})
        base = prefix + "/projects/" + project["id"]
        dataset = await create(
            base + "/datasets",
            {
                "name": "Questions",
                "items": [{"q": "question"} for _ in range(options.get("rows", 1))],
            },
        )
        prompt = await create(base + "/prompts", {"name": "Question", "user_template": "{{q}}"})
        body = dict(
            id=str(uuid.uuid4()),
            name="Offline run",
            provider="groq",
            model=entry.model,
            max_output_tokens=16,
            dataset_id=dataset["id"],
            prompt_version_id=prompt["version"]["id"],
        )
        yield Demo(
            client,
            org,
            worker_engine,
            settings,
            runtime,
            methods,
            member,
            prefix + "/budget",
            base + "/experiments",
            body,
            reply,
            keys,
        )


async def test_offline_financial_execution(demo: Demo) -> None:
    quote = await demo.client.post(demo.url + "/estimate", json=demo.body, headers=demo.headers)
    assert quote.status_code == 200, quote.text
    await demo.launch()
    execution = await demo.take()
    await execute(execution, asyncio.Event(), execution.fake, demo.runtime)
    page = (await demo.client.get(demo.experiment + "/results")).json()
    assert page["experiment"]["status"] == "completed", page
    (row,) = page["items"]
    assert row["output_text"] == "Answer" and row["attempts"] == 1
    assert (
        row["input_tokens"],
        row["cached_input_tokens"],
        row["output_tokens"],
        row["reasoning_tokens"],
    ) == (8, 2, 4, 3)
    assert row["cost_basis"] == "measured" and Decimal(row["nominal_cost_usd"]) == Decimal(
        "0.000001725"
    )
    summary = (await demo.client.get(demo.budget_url)).json()
    assert Decimal(summary["available_usd"]) == Decimal("0.999998275")
    before = await demo.ledger()
    assert sorted(e[0] for e in before) == ["actual", "pool_set", "release", "reserve"]
    item = await demo.history()
    assert item["status"] == "completed" and item["resolved_rows"] == item["total_rows"] == 1
    assert item["cost"]["state"] == "measured"
    assert Decimal(item["cost"]["nominal_usd"]) == Decimal("0.000001725")
    demo.settings.groq_launch_enabled = False
    replay = await demo.client.post(demo.url, json=demo.body, headers=demo.headers)
    assert replay.status_code == 200 and replay.json()["status"] == "completed"
    assert await demo.ledger() == before
    assert demo.methods == ["GET", "POST"]


async def next_send(demo: Demo, worker: FinancialExecution) -> Send:
    row = await worker.candidate()
    assert isinstance(row, Candidate)
    authorized = await worker.authorize(row, demo.runtime)
    assert authorized
    return authorized


async def deliver(demo: Demo, worker: FinancialExecution, send: Send) -> None:
    result = await demo.runtime.adapter.complete(send.row.request, send.secret)
    await worker.record_outcome(send, result, 1)


async def expire(demo: Demo, job: uuid.UUID) -> None:
    async with demo.worker.begin() as conn:
        await conn.execute(
            text("UPDATE job_queue SET lease_until=clock_timestamp() WHERE id=:job"), {"job": job}
        )


@pytest.mark.parametrize("demo", [{"rows": 3, "dollars": True}], indirect=True)
async def test_requeued_stop_releases_original_less_two(demo: Demo) -> None:
    launched = await demo.launch()
    reserve = Decimal(launched["cell"]["reserved_usd"])
    worker = await demo.take()
    assert await worker.initialize()
    payload = response_data()
    payload["usage"] = {"prompt_tokens": 1996, "completion_tokens": 4}
    demo.reply.append(httpx2.Response(200, json=payload))
    await deliver(demo, worker, await next_send(demo, worker))

    async def offline_connect(req: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("synthetic", request=req)

    demo.reply.append(offline_connect)
    await deliver(demo, worker, await next_send(demo, worker))
    await worker.requeue()
    cancelled = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
    assert cancelled.json()["status"] == "cancelling"
    new = await demo.take()
    assert not await new.initialize()
    entries = await demo.ledger()
    assert [r[2] for r in entries if r[0] == "actual"] == [2]
    assert [r[2] for r in entries if r[0] == "release"] == [reserve - 2]
    assert (await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)).json()[
        "status"
    ] == "cancelled"
    assert await demo.ledger() == entries


async def test_lost_authorization_ack_never_dispatches_replacement(demo: Demo) -> None:
    await demo.launch()
    worker = await demo.take()
    assert await worker.initialize()
    send = await next_send(demo, worker)
    await expire(demo, worker.job.id)
    takeover = await demo.take()
    await execute(takeover, asyncio.Event(), takeover.fake, demo.runtime)
    entries = await demo.ledger()
    row = (await demo.client.get(demo.experiment + "/results")).json()["items"][0]
    assert (row["status"], row["attempts"], row["cost_basis"]) == ("unknown", 1, "estimated")
    assert [x[2] for x in entries if x[0] == "actual"] == [send.row.estimate]
    assert demo.methods == ["GET"]
    cost = (await demo.history())["cost"]
    assert cost["state"] == "estimated" and Decimal(cost["nominal_usd"]) == send.row.estimate
    # Resume the original sender *after* takeover and deliver its response.
    with pytest.raises(LeaseLost):
        await deliver(demo, worker, send)
    assert demo.methods == ["GET", "POST"] and await demo.ledger() == entries


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_stale_callback_in_same_lease(demo: Demo) -> None:
    await demo.launch()
    worker = await demo.take()
    assert await worker.initialize()
    first = await next_send(demo, worker)
    await worker.record_outcome(first, ProviderFailure("provider_unreachable"), 1)
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text("UPDATE results SET next_attempt_at=clock_timestamp() WHERE id=:id"),
            {"id": first.row.id},
        )
    second = await next_send(demo, worker)
    assert second.row.id == first.row.id and second.row.attempts == 1
    before = await demo.ledger()
    await worker.record_outcome(first, ProviderFailure("provider_key_rejected", 401), 1)
    assert await demo.ledger() == before
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        assert (
            await conn.execute(
                text("SELECT status,attempts FROM results WHERE id=:id"), {"id": first.row.id}
            )
        ).one() == ("running", 2)
        assert (
            await conn.scalar(
                text("SELECT status FROM provider_keys WHERE org_id=:org"), {"org": demo.org}
            )
            == "valid"
        )
    await deliver(demo, worker, second)
    await deliver(demo, worker, await next_send(demo, worker))


class BrokenBody(httpx2.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"error":'
        raise httpx2.ReadError("synthetic truncated body")


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_failed_without_usage_survives_close(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    demo.reply.append(httpx2.Response(400, stream=BrokenBody()))
    await demo.launch()
    worker = await demo.take()
    assert await worker.initialize()
    first = await next_send(demo, worker)
    await deliver(demo, worker, first)
    row = (await demo.client.get(demo.experiment + "/results")).json()["items"][0]
    assert (row["status"], row["error_code"], row["http_status"], row["cost_basis"]) == (
        "failed",
        "request_rejected",
        400,
        "estimated",
    )
    assert row["input_tokens"] is None
    assert (
        Decimal((await demo.client.get(demo.budget_url)).json()["pending_estimated_usd"])
        == first.row.estimate
    )
    pending = await demo.history()
    assert pending["status"] == "running" and pending["resolved_rows"] == 1
    assert pending["cost"] == {
        "state": "pending",
        "nominal_usd": None,
        "estimated_usd": None,
        "measured_usd": None,
        "has_unavailable_cost": False,
    }
    selected, committed = asyncio.Event(), asyncio.Event()
    execute_sql = AsyncSession.execute

    async def pause_history(self: AsyncSession, statement: Any, *args: Any, **kwargs: Any) -> Any:
        result = await execute_sql(self, statement, *args, **kwargs)
        if "FROM experiments" in str(statement) and not selected.is_set():
            selected.set()
            await committed.wait()
        return result

    monkeypatch.setattr(AsyncSession, "execute", pause_history)
    async with anyio.create_task_group() as tasks:

        async def read_during_settlement() -> None:
            assert await demo.history() == pending

        tasks.start_soon(read_during_settlement)
        with anyio.fail_after(10):
            await selected.wait()
            await deliver(demo, worker, await next_send(demo, worker))
            committed.set()
    closed = await demo.history()
    assert closed["status"] == "completed_with_errors" and closed["resolved_rows"] == 2
    cost = closed["cost"]
    assert cost["state"] == "mixed" and cost["has_unavailable_cost"] is False
    assert Decimal(cost["estimated_usd"]) == first.row.estimate
    assert Decimal(cost["measured_usd"]) == Decimal("0.000001725")
    assert Decimal(cost["nominal_usd"]) == first.row.estimate + Decimal("0.000001725")
    ledger = await demo.ledger()
    assert demo.methods == ["GET", "POST", "POST"]
    assert [e[2] for e in ledger if e[3] == "estimated"] == [first.row.estimate]
    assert sum(e[0] == "release" for e in ledger) == 1


async def test_commit_ack_lost_after_terminal_result(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    await demo.launch()
    worker = await demo.take()
    original = worker.record_outcome
    calls = 0

    async def lose_ack(
        send: Send, outcome: CompletionResult | ProviderFailure, latency: int
    ) -> None:
        nonlocal calls
        calls += 1
        await original(send, outcome, latency)
        if calls == 1:
            raise DBAPIError(
                None, None, ConnectionError("synthetic lost ACK"), connection_invalidated=True
            )

    monkeypatch.setattr(worker, "record_outcome", lose_ack)
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
    assert calls == 1 and demo.methods == ["GET", "POST"]
    assert sorted(e[0] for e in await demo.ledger()) == ["actual", "pool_set", "release", "reserve"]


async def test_terminal_overrun_partial_topup_and_replay(demo: Demo) -> None:
    await demo.launch()
    payload = response_data()
    payload["usage"] = {"prompt_tokens": 20_000_000, "completion_tokens": 4}
    demo.reply.append(httpx2.Response(200, json=payload))
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
    detail = (await demo.client.get(demo.experiment)).json()
    assert detail["cell"]["error_code"] == "budget_exhausted"
    entries = await demo.ledger()
    reserve = Decimal(detail["cell"]["reserved_usd"])
    (measured,) = [e[2] for e in entries if e[0] == "actual"]
    assert [e[2] for e in entries if e[1] == "overrun"] == [measured - reserve]
    assert [e[2] for e in entries if e[0] == "release"] == [0]
    owner = await sign_in(demo.client, "alice@example.com")
    op = {"operation_id": str(uuid.uuid4()), "amount_usd": "1.1"}
    partial = await demo.client.put(demo.budget_url, json=op, headers=owner)
    assert partial.status_code == 200 and Decimal(partial.json()["summary"]["available_usd"]) < 0
    refusal = await demo.client.put(
        demo.budget_url, json={"operation_id": str(uuid.uuid4()), "amount_usd": "1"}, headers=owner
    )
    assert refusal.status_code == 409
    await demo.client.put(
        demo.budget_url, json={"operation_id": str(uuid.uuid4()), "amount_usd": "2"}, headers=owner
    )
    replay = await demo.client.put(demo.budget_url, json=op, headers=owner)
    assert replay.json()["operation_revision"] == 2
    assert Decimal(replay.json()["summary"]["pool_total_usd"]) == 2


async def test_direct_sql_cascade_and_downgrade(
    demo: Demo, app_engine: AsyncEngine, everyone: World, alembic_config: Config
) -> None:
    run = await demo.launch()

    async def cascade() -> None:
        async with app_engine.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("SELECT set_config('app.user_id',:user,true)"), {"user": str(everyone.carol)}
            )
            await conn.execute(
                text("DELETE FROM projects WHERE org_id=:org AND id=:project"),
                {"org": demo.org, "project": uuid.UUID(run["project_id"])},
            )

    with pytest.raises(IntegrityError, match="experiment is active"):
        await cascade()
    assert (await demo.client.get(demo.experiment)).status_code == 200
    cancelled = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
    assert cancelled.json()["status"] == "cancelled"
    before = await demo.ledger()
    await cascade()
    assert (await demo.client.get(demo.experiment)).status_code == 404
    assert await demo.ledger() == before
    async with app_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(everyone.org_b)})
        assert await conn.scalar(text("SELECT count(*) FROM budget_ledger")) == 0
    with pytest.raises(IntegrityError, match="preserve_financial_history"):
        await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0011")
    assert await demo.ledger() == before


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_ninth_authorization_is_last_for_that_row(demo: Demo) -> None:
    await demo.launch()
    worker = await demo.take()
    assert await worker.initialize()
    # Persist a previous safe-retry history. The first POST in this test occupies slot nine.
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text("""UPDATE results SET attempts=8, estimated_input_tokens=520,
            row_estimate_usd=0.0000438,network_retries=3,refusal_retries=4
            WHERE cell_id=:cell AND item_idx=0"""),
            {"cell": worker.job.cell_id},
        )

    async def unreachable(req: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("synthetic", request=req)

    demo.reply.append(unreachable)
    first = await next_send(demo, worker)
    assert first.row.attempts == 8
    await deliver(demo, worker, first)
    second = await next_send(demo, worker)
    assert second.row.attempts == 0 and second.row.id != first.row.id
    await deliver(demo, worker, second)
    items = (await demo.client.get(demo.experiment + "/results")).json()["items"]
    assert [(r["attempts"], r["error_code"]) for r in items] == [(9, "retry_exhausted"), (1, None)]
    assert demo.methods == ["GET", "POST", "POST"]


@pytest.mark.parametrize("demo", [{"rows": 2224}], indirect=True)
async def test_twenty_thousandth_authorization_survives_restart(demo: Demo) -> None:
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text("""UPDATE results SET attempts=CASE WHEN item_idx<2222 THEN 9 ELSE 1 END,
            status=CASE WHEN item_idx<2222 THEN 'failed' ELSE 'pending' END,
            estimated_input_tokens=520,row_estimate_usd=0.0000438,cost_basis='zero',cost_usd=0
            WHERE cell_id=:cell AND item_idx<=2222"""),
            {"cell": w.job.cell_id},
        )
    row = await w.candidate()
    assert isinstance(row, Candidate)
    a, b = await asyncio.gather(w.authorize(row, demo.runtime), w.authorize(row, demo.runtime))
    sends = [s for s in (a, b) if s is not None]
    assert len(sends) == 1
    await deliver(demo, w, sends[0])
    await w.requeue()
    new = await demo.take()
    await execute(new, asyncio.Event(), new.fake, demo.runtime)
    run = (await demo.client.get(demo.experiment)).json()
    assert run["cell"]["error_code"] == "cap_exhausted" and run["counts"]["not_run"] == 1
    assert demo.methods == ["GET", "POST"]
    assert sum(e[0] == "release" for e in await demo.ledger()) == 1


async def test_cross_tenant_overlapping_credentials(
    demo: Demo,
    everyone: World,
    other_client: AsyncClient,
    superuser_database_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    second = "offline-canary-tenant-two"
    replacement = "offline-canary-replacement"
    demo.keys.update((second, replacement))
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    send = await next_send(demo, w)
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed(req: httpx2.Request) -> httpx2.Response:
        assert req.headers["authorization"] == "Bearer " + CANARY
        entered.set()
        await release.wait()
        return httpx2.Response(
            200,
            json=response_data(
                content=base64.b64encode(CANARY.encode()).decode(), request_id=CANARY
            ),
            headers={"Set-Cookie": "untrusted=1"},
        )

    demo.reply.append(delayed)
    caplog.set_level(logging.DEBUG)
    async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
        tasks.create_task(deliver(demo, w, send))
        await entered.wait()
        bob = await sign_in(other_client, "bob@example.com")
        prefix = f"/api/orgs/{everyone.org_b}"
        key = await other_client.post(
            prefix + "/provider-keys", headers=bob, json={"provider": "groq", "api_key": second}
        )
        assert key.status_code == 201
        key_b = uuid.UUID(key.json()["id"])
        demo.settings.groq_free_revisions |= {(everyone.org_b, key_b, 1)}
        owner = await sign_in(demo.client, "alice@example.com")
        (old,) = (
            await demo.client.get(demo.budget_url.replace("/budget", "/provider-keys"))
        ).json()
        replace_url = demo.budget_url.replace(
            "/budget", f"/provider-keys/groq/{old['id']}?expected_revision=1"
        )
        changed = await demo.client.put(replace_url, headers=owner, json={"api_key": replacement})
        assert changed.status_code == 200, changed.text
        release.set()
    funded = await other_client.put(
        prefix + "/budget", json={"operation_id": str(uuid.uuid4()), "amount_usd": "1"}, headers=bob
    )
    assert funded.status_code == 200
    project = (
        await other_client.post(prefix + "/projects", json={"name": "B"}, headers=bob)
    ).json()
    base = prefix + "/projects/" + project["id"]
    dataset = (
        await other_client.post(
            base + "/datasets", json={"name": "B", "items": [{"q": "B"}]}, headers=bob
        )
    ).json()
    prompt = (
        await other_client.post(
            base + "/prompts", json={"name": "B", "user_template": "{{q}}"}, headers=bob
        )
    ).json()
    body = {
        **demo.body,
        "id": str(uuid.uuid4()),
        "dataset_id": dataset["id"],
        "prompt_version_id": prompt["version"]["id"],
    }
    assert (
        await other_client.post(base + "/experiments", json=body, headers=bob)
    ).status_code == 201

    async def reflect(req: httpx2.Request) -> httpx2.Response:
        assert req.headers["authorization"] == "Bearer " + second and "cookie" not in req.headers
        return httpx2.Response(200, json=response_data(content=second))

    demo.reply.append(reflect)
    wb = await demo.take()
    assert wb.job.org_id == everyone.org_b
    await execute(wb, asyncio.Event(), wb.fake, demo.runtime)
    forms = [
        s
        for key_value in (CANARY, second, replacement)
        for s in (
            key_value,
            base64.b64encode(key_value.encode()).decode(),
            key_value.encode().hex(),
        )
    ]
    for browser, run in (
        (demo.client, demo.experiment),
        (other_client, prefix + "/experiments/" + body["id"]),
    ):
        response = await browser.get(run + "/results")
        row = response.json()["items"][0]
        assert (
            row["status"] == "failed"
            and row["cost_basis"] == "measured"
            and row["output_text"] is None
        )
        assert all(s not in response.text + str(response.headers) for s in forms)
    # The disposable DBA observes even append-only audit and encrypted columns.
    # All API and worker operations above run as their normal database roles.
    audit = create_engine(superuser_database_url)
    try:
        async with audit.begin() as conn:
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            tables = list(
                await conn.scalars(
                    text("SELECT quote_ident(tablename) FROM pg_tables WHERE schemaname='public'")
                )
            )
            assert {
                "results",
                "budget_ledger",
                "provider_keys",
                "provider_key_events",
                "job_queue",
            } <= set(tables)
            for table in tables:
                rows = await conn.scalars(
                    text(f"SELECT row_to_json(t)::text FROM public.{table} t")
                )
                assert all(secret not in value for value in rows for secret in forms), table
    finally:
        await audit.dispose()
    assert all(s not in caplog.text for s in forms)


async def test_hanging_close_is_bounded() -> None:
    closed = asyncio.Event()

    class Hanging(httpx2.MockTransport):
        async def aclose(self) -> None:
            closed.set()
            await asyncio.Event().wait()

    async with asyncio.timeout(1):
        async with open_groq(
            RunSettings(worker_shutdown_grace_seconds=0.03),
            transport=Hanging(lambda _: pytest.fail("unexpected HTTP")),
        ):
            pass
    assert closed.is_set()


@pytest.mark.parametrize("first", ["launch", "pool", "overrun"])
async def test_launch_serializes_with_pool_and_overrun(
    demo: Demo, app_engine: AsyncEngine, first: str
) -> None:
    from worker_support import wait_for_blocker

    owner = await sign_in(demo.client, "alice@example.com")

    async def put(amount: str):
        return await demo.client.put(
            demo.budget_url,
            headers=owner,
            json={"amount_usd": amount, "operation_id": str(uuid.uuid4())},
        )

    w = send = None
    if first == "overrun":
        run = await demo.client.post(demo.url, headers=owner, json=demo.body)
        assert run.status_code == 201
        w = await demo.take()
        assert await w.initialize()
        send = await next_send(demo, w)
        payload = response_data()
        payload["usage"] = {"prompt_tokens": 20_000_000, "completion_tokens": 4}
        demo.reply.append(httpx2.Response(200, json=payload))
        demo.body["id"] = str(uuid.uuid4())

    async def launch():
        return await demo.client.post(demo.url, headers=owner, json=demo.body)

    async with (
        app_engine.connect() as observer,
        app_engine.connect() as holder,
        asyncio.timeout(10),
    ):
        tx = await holder.begin()
        await lock_org(holder, demo.org)
        if first == "overrun":
            assert w is not None and send is not None
            a = asyncio.create_task(deliver(demo, w, send))
        else:
            a = asyncio.create_task(launch() if first == "launch" else put("0"))
        await wait_for_blocker(observer, holder)
        b = asyncio.create_task(put("0") if first == "launch" else launch())
        await tx.commit()
        ra, rb = await asyncio.gather(a, b)
    if first == "overrun":
        assert rb.status_code == 409 and rb.json()["error"]["code"] == "budget_insufficient"
        entries = await demo.ledger()
        assert [e[2] for e in entries if e[0] == "release"] == [0]
    else:
        assert ra is not None and ra.status_code in (200, 201) and rb.status_code == 409


def _crash_worker(url: str, settings_json: str, prices_json: str, phase: str, marker: str) -> None:
    """A separate process is killed only after publishing the selected durable boundary."""

    async def run() -> None:
        settings = RunSettings.model_validate_json(settings_json)
        snapshot = PriceSnapshot.model_validate_json(prices_json)
        models_catalog.load_price_snapshot = lambda: snapshot
        engine = create_engine(url)

        async def barrier(label: str) -> None:
            if phase == label:
                await anyio.Path(marker).write_text(label, encoding="ascii")
                await asyncio.Event().wait()

        async def respond(_: httpx2.Request) -> httpx2.Response:
            await anyio.Path(marker + ".post").write_text("1", encoding="ascii")
            await barrier("after_post")
            return httpx2.Response(200, json=response_data())

        if phase == "before_commit":
            from benchpress_worker import settlement

            close = settlement.close

            async def hold_close(conn: AsyncConnection, job: Claim, reservation: uuid.UUID) -> None:
                await close(conn, job, reservation)
                await barrier("before_commit")

            settlement.close = hold_close
        async with open_groq(settings, transport=httpx2.MockTransport(respond)) as adapter:
            runtime = Runtime(adapter, load_key_cipher("dev", {}))
            job = await claim(engine, settings)
            assert job
            worker = FinancialExecution(engine, job, settings, Fake("dev", settings))
            assert await worker.initialize()
            row = await worker.candidate()
            assert isinstance(row, Candidate)
            await barrier("before_authorize")
            send = await worker.authorize(row, runtime)
            assert send
            await barrier("before_post")
            outcome = await adapter.complete(row.request, send.secret)
            await worker.record_outcome(send, outcome, 2)
            await barrier("after_close")

    asyncio.run(run())


@pytest.mark.parametrize(
    "phase", ["before_authorize", "before_post", "after_post", "before_commit", "after_close"]
)
async def test_financial_worker_process_kill(
    demo: Demo, worker_database_url: str, tmp_path: Path, phase: str
) -> None:
    await demo.launch()
    marker = tmp_path / "reached"
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_worker,
        args=(
            worker_database_url,
            demo.settings.model_dump_json(),
            models_catalog.load_price_snapshot().model_dump_json(),
            phase,
            str(marker),
        ),
    )
    process.start()
    try:
        async with asyncio.timeout(25):
            while not marker.exists() or marker.read_text(encoding="ascii") != phase:
                assert process.is_alive()
                await asyncio.sleep(0.02)
    finally:
        if process.is_alive():
            process.kill()
        await asyncio.to_thread(process.join, 5)
    assert process.exitcode is not None
    if phase != "after_close":
        async with demo.worker.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE job_queue SET lease_until=clock_timestamp() WHERE org_id=:org AND "
                    "state='running'"
                ),
                {"org": demo.org},
            )
        new = await demo.take()
        await execute(new, asyncio.Event(), new.fake, demo.runtime)
    else:
        assert await claim(demo.worker, demo.settings) is None
    observed = int(await anyio.Path(str(marker) + ".post").exists()) + demo.methods.count("POST")
    assert observed == (0 if phase == "before_post" else 1)
    events = await demo.ledger()
    assert sum(e[0] == "actual" for e in events) == sum(e[0] == "release" for e in events) == 1
    row = (await demo.client.get(demo.experiment + "/results")).json()["items"][0]
    assert row["attempts"] == 1
    assert row["cost_basis"] == (
        "estimated" if phase in ("before_post", "after_post", "before_commit") else "measured"
    )


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_worker_actual_requires_its_fence_and_economic_identity(demo: Demo) -> None:
    await demo.launch()
    worker = await demo.take()
    assert await worker.initialize()
    send = await next_send(demo, worker)
    await deliver(demo, worker, send)
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        other = await conn.scalar(
            text("SELECT id FROM results WHERE cell_id=:cell AND status='pending'"),
            {"cell": worker.job.cell_id},
        )
        args = {
            "org": demo.org,
            "job": str(worker.job.id),
            "token": str(worker.job.token),
            "other": other,
        }
        for change in ("amount", "result", "basis", "generation", "token", "org", "duplicate"):
            async with conn.begin_nested() as sp:
                await conn.execute(
                    text(
                        "SELECT set_config('app.claim_id',:job,true),"
                        "set_config('app.claim_token',:token,true)"
                    ),
                    {**args, "token": "0" if change == "token" else args["token"]},
                )
                # Each candidate differs from the accepted event in one identity field.
                sql = """INSERT INTO budget_ledger(org_id,kind,reservation_id,experiment_id,
                    cell_id,result_id,
                        generation,result_status,amount_usd,basis,input_tokens,output_tokens,cached_input_tokens,reasoning_tokens)
                    SELECT org_id,'actual',reservation_id,experiment_id,cell_id,
                        CASE WHEN :change='result' THEN :other ELSE result_id END,
                        generation+CASE WHEN :change='generation' THEN 1 ELSE 0 END,result_status,
                        amount_usd+CASE WHEN :change='amount' THEN 1 ELSE 0 END,
                        CASE WHEN :change='basis' THEN 'estimated' ELSE basis END,
                        input_tokens,output_tokens,cached_input_tokens,reasoning_tokens
                    FROM budget_ledger WHERE org_id=:org AND kind='actual'"""
                if change == "org":
                    await conn.execute(SET_ORG, {"v": str(uuid.uuid4())})
                    assert (await conn.execute(text(sql), {**args, "change": change})).rowcount == 0
                elif change == "duplicate":
                    with pytest.raises(IntegrityError, match="uq_budget_actual"):
                        await conn.execute(text(sql), {**args, "change": change})
                else:
                    with pytest.raises(ProgrammingError, match="row-level security"):
                        await conn.execute(text(sql), {**args, "change": change})
                await sp.rollback()
    assert sum(e[0] == "actual" for e in await demo.ledger()) == 1


async def test_pool_lock_allows_lock_only(
    demo: Demo, app_engine: AsyncEngine, everyone: World
) -> None:
    async with app_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text("SELECT set_config('app.user_id',:user,true)"), {"user": str(everyone.alice)}
        )
        assert (
            await conn.scalar(
                text("SELECT org_id FROM budget_pools WHERE org_id=:org FOR UPDATE"),
                {"org": demo.org},
            )
            == demo.org
        )
        for sql in (
            "UPDATE budget_pools SET created_at=now() WHERE org_id=:org",
            "UPDATE budget_ledger SET amount_usd=0 WHERE org_id=:org",
            "DELETE FROM budget_ledger WHERE org_id=:org",
            "TRUNCATE budget_ledger",
        ):
            async with conn.begin_nested() as sp:
                with pytest.raises(ProgrammingError):
                    await conn.execute(text(sql), {"org": demo.org})
                await sp.rollback()


async def test_scheduler_survives_lost_authorization_ack(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    from benchpress_worker.runner import serve

    first = await demo.launch()
    demo.body["id"] = str(uuid.uuid4())
    await demo.launch()
    lost = asyncio.Event()
    stop = asyncio.Event()
    authorize = FinancialExecution.authorize

    async def lose_ack(worker: FinancialExecution, row: Candidate, runtime: Runtime):
        send = await authorize(worker, row, runtime)
        if send and str(worker.job.cell_id) == first["cell"]["id"] and not lost.is_set():
            lost.set()
            raise DBAPIError(
                None, None, ConnectionError("lost commit ACK"), connection_invalidated=True
            )
        return send

    settled = asyncio.Event()
    record = FinancialExecution.record_outcome

    async def observe(
        worker: FinancialExecution,
        send: Send,
        outcome: CompletionResult | ProviderFailure,
        latency: int,
    ) -> None:
        await record(worker, send, outcome, latency)
        settled.set()

    monkeypatch.setattr(FinancialExecution, "record_outcome", observe)
    monkeypatch.setattr(FinancialExecution, "authorize", lose_ack)
    async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
        tasks.create_task(
            serve(demo.worker, demo.settings, Fake("dev", demo.settings), stop, demo.runtime)
        )
        await lost.wait()
        await settled.wait()
        assert (await demo.client.get(demo.experiment)).json()["status"] == "completed"
        stop.set()
    assert demo.methods == ["GET", "POST"]
    async with demo.worker.begin() as conn:
        await conn.execute(
            text("UPDATE job_queue SET lease_until=clock_timestamp() WHERE state='running'")
        )
    takeover = await demo.take()
    await execute(takeover, asyncio.Event(), takeover.fake, demo.runtime)
    assert demo.methods == ["GET", "POST"]
    assert sorted(e[3] for e in await demo.ledger() if e[0] == "actual") == [
        "estimated",
        "measured",
    ]


async def test_takeover_receipt_discards_late_measured_outcome(demo: Demo) -> None:
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    send = await next_send(demo, w)
    result = await demo.runtime.adapter.complete(send.row.request, send.secret)
    await expire(demo, w.job.id)
    other = await demo.take()
    await execute(other, asyncio.Event(), other.fake, demo.runtime)
    with pytest.raises(LeaseLost):
        await w.receipt(send, result)
    assert demo.methods == ["GET", "POST"]
    assert [r[3] for r in await demo.ledger() if r[0] == "actual"] == ["estimated"]


async def test_app_cannot_remove_an_authorized_dataset_item(
    demo: Demo, app_engine: AsyncEngine
) -> None:
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    await next_send(demo, w)
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with app_engine.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("DELETE FROM dataset_items WHERE org_id=:org"), {"org": demo.org}
            )


async def test_priced_unknown_requires_durable_cost(demo: Demo) -> None:
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    send = await next_send(demo, w)
    with pytest.raises(ProgrammingError, match="row-level security"):
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("UPDATE results SET status='unknown' WHERE id=:id"), {"id": send.row.id}
            )


async def test_worker_key_check_preserves_last_post_permit(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = models_catalog.load_price_snapshot()
    model = snapshot.models[0].model_copy(update={"rpd": 1})
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: snapshot.model_copy(update={"models": (model,)}),
    )
    await demo.launch()
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text("UPDATE provider_keys SET status='unverified' WHERE org_id=:org"),
            {"org": demo.org},
        )
    w = await demo.take()
    await execute(w, asyncio.Event(), w.fake, demo.runtime)
    assert demo.methods == ["GET", "GET", "POST"]
    assert (await demo.client.get(demo.experiment)).json()["status"] == "completed"


@pytest.mark.parametrize("demo", [{"rows": 4}], indirect=True)
async def test_three_unpriced_refusals_stop_with_three_estimates(demo: Demo) -> None:
    demo.reply.extend(httpx2.Response(413) for _ in range(4))
    await demo.launch()
    w = await demo.take()
    await execute(w, asyncio.Event(), w.fake, demo.runtime)
    assert demo.methods == ["GET", "POST", "POST", "POST"]
    page = (await demo.client.get(demo.experiment + "/results")).json()
    assert page["experiment"]["cell"]["error_code"] == "request_refused_by_provider"
    assert [row["status"] for row in page["items"]] == ["failed", "failed", "failed", "not_run"]
    assert [r[3] for r in await demo.ledger() if r[0] == "actual"] == ["estimated"] * 3


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_successful_response_cannot_impose_retry_after(demo: Demo) -> None:
    demo.reply.append(httpx2.Response(200, json=response_data(), headers={"retry-after": "999999"}))
    await demo.launch()
    w = await demo.take()
    await execute(w, asyncio.Event(), w.fake, demo.runtime)
    assert (await demo.client.get(demo.experiment)).json()["status"] == "completed"
    assert demo.methods == ["GET", "POST", "POST"]


def test_remote_reset_times_expire_with_their_quota_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from benchpress_api.providers.base import RateLimits
    from benchpress_worker import limiter

    clock = [100.0]
    monkeypatch.setattr(limiter, "monotonic", lambda: clock[0])
    model = (
        PriceSnapshot.model_validate_json(
            (Path(__file__).parents[1] / "fixtures/prices-synthetic.json").read_bytes()
        )
        .models[0]
        .model_copy(update={"rpm": 4, "rpd": 10, "tpm": 200})
    )
    for limits, horizon in (
        (RateLimits(remaining_tokens=0, reset_tokens="999d"), 60),
        (RateLimits(remaining_requests=0, reset_requests="999d"), 86400),
    ):
        bucket = limiter.Limiter()
        org = uuid.uuid4()
        permit = bucket.admit(org, model, 20)
        assert isinstance(permit, limiter.Permit)
        bucket.settle(org, model.model, permit, None, limits, rate_limited=False)
        clock[0] += horizon
        assert isinstance(bucket.admit(org, model, 20), limiter.Permit)


async def test_unapproved_replacement_blocks_new_and_queued_launches(demo: Demo) -> None:
    await demo.launch()
    queued_url = demo.experiment
    manager = await sign_in(demo.client, "alice@example.com")
    (old,) = (await demo.client.get(demo.budget_url.replace("/budget", "/provider-keys"))).json()
    new_key = "offline-only-new-revision"
    demo.keys.add(new_key)
    url = demo.budget_url.replace("/budget", f"/provider-keys/groq/{old['id']}?expected_revision=1")
    changed = await demo.client.put(url, headers=manager, json={"api_key": new_key})
    assert changed.status_code == 200 and changed.json()["revision"] == 2
    demo.body["id"] = str(uuid.uuid4())
    rejected = await demo.client.post(demo.url, json=demo.body, headers=manager)
    assert rejected.json()["error"]["code"] == "provider_key_unavailable"
    w = await demo.take()
    await execute(w, asyncio.Event(), w.fake, demo.runtime)
    result = (await demo.client.get(queued_url + "/results")).json()
    assert result["experiment"]["cell"]["error_code"] == "provider_key_unavailable"
    assert result["items"][0]["attempts"] == 0
    assert demo.methods == ["GET", "GET"]


def test_positive_remaining_header_limits_the_next_admission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from benchpress_api.providers.base import RateLimits
    from benchpress_worker import limiter

    clock = [10.0]
    monkeypatch.setattr(limiter, "monotonic", lambda: clock[0])
    entry = PriceSnapshot.model_validate_json(
        (Path(__file__).parents[1] / "fixtures/prices-synthetic.json").read_bytes()
    ).models[0]
    model = entry.model_copy(update={"rpm": 99, "rpd": 99, "tpm": 1000})
    org = uuid.uuid4()
    bucket = limiter.Limiter()
    first = bucket.admit(org, model, 20)
    assert isinstance(first, limiter.Permit)
    bucket.settle(
        org,
        model.model,
        first,
        None,
        RateLimits(
            remaining_requests=1, remaining_tokens=5, reset_tokens="2s", reset_requests="5s"
        ),
        rate_limited=False,
    )
    assert bucket.admit(org, model, 6) == 2
    assert isinstance(bucket.admit(org, model, 5), limiter.Permit)
    assert bucket.admit(org, model, 1) == 5
    clock[0] += 5
    assert isinstance(bucket.admit(org, model, 6), limiter.Permit)


async def test_estimate_uses_distinct_rate_and_budget_token_counts(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = models_catalog.load_price_snapshot()
    model = snapshot.models[0].model_copy(update={"tpm": 200, "tpd": 100, "rpm": 99})
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: snapshot.model_copy(update={"models": (model,)}),
    )
    preview = await demo.client.post(demo.url + "/estimate", json=demo.body, headers=demo.headers)
    assert preview.status_code == 200
    assert preview.json()["warnings"] == ["estimate_exceeds_tpd"]
    # Eight input bytes, 128 limiter overhead and 16 output tokens at 200 tokens/min.
    assert preview.json()["estimated_seconds"] == 44
    assert [r[0] for r in await demo.ledger()] == ["pool_set"]


async def test_priced_commit_probe_rejects_expired_lease(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    row = await w.candidate()
    assert isinstance(row, Candidate)
    original = w.probe

    async def delayed_commit_ack() -> None:
        await expire(demo, w.job.id)
        await original()

    monkeypatch.setattr(w, "probe", delayed_commit_ack)
    with pytest.raises(LeaseLost):
        await w.authorize(row, demo.runtime)
    new = await demo.take()
    await execute(new, asyncio.Event(), new.fake, demo.runtime)
    assert demo.methods == ["GET"]
    assert [r[3] for r in await demo.ledger() if r[0] == "actual"] == ["estimated"]


async def test_storage_and_snapshot_survive_price_change(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    demo.settings.org_storage_quota_bytes = demo.settings.stored_output_max_bytes
    await demo.launch()
    original = demo.experiment
    demo.body["id"] = str(uuid.uuid4())
    denied = await demo.client.post(demo.url, json=demo.body, headers=demo.headers)
    assert denied.json()["error"]["code"] == "storage_quota_exceeded"
    old = models_catalog.load_price_snapshot()
    model = old.models[0].model_copy(
        update={
            "prices": Prices.model_validate(
                {"input_usd_per_token": "0.001", "output_usd_per_token": "0.001"}
            )
        }
    )
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: old.model_copy(update={"version": 2, "models": (model,)}),
    )
    worker = await demo.take()
    await execute(worker, asyncio.Event(), worker.fake, demo.runtime)
    row = (await demo.client.get(original + "/results")).json()["items"][0]
    assert row["price_table_version"] == 1 and Decimal(row["nominal_cost_usd"]) == Decimal(
        "0.000001725"
    )
    demo.settings.org_storage_quota_bytes += len(row["output_text"].encode())
    await demo.launch()
    assert len([r for r in await demo.ledger() if r[1] == "original"]) == 2


@pytest.mark.parametrize("cause", ["revoked", "demoted", "reauth"])
async def test_budget_rechecks_access_after_org_lock(
    demo: Demo, app_engine: AsyncEngine, everyone: World, cause: str
) -> None:
    from worker_support import wait_for_blocker

    owner = await sign_in(demo.client, "alice@example.com")
    before = await demo.ledger()
    async with app_engine.connect() as observer, app_engine.begin() as holder, asyncio.timeout(12):
        await lock_org(holder, demo.org)
        request = asyncio.create_task(
            demo.client.put(
                demo.budget_url,
                headers=owner,
                json={"amount_usd": "3", "operation_id": str(uuid.uuid4())},
            )
        )
        await wait_for_blocker(observer, holder)
        await holder.execute(SET_ORG, {"v": str(demo.org)})
        if cause == "demoted":
            await holder.execute(
                text("UPDATE memberships SET role='member' WHERE org_id=:org AND user_id=:user"),
                {"org": demo.org, "user": everyone.alice},
            )
        elif cause == "revoked":
            await holder.execute(
                text("UPDATE sessions SET revoked_at=clock_timestamp() WHERE user_id=:user"),
                {"user": everyone.alice},
            )
        else:
            await holder.execute(
                text(
                    "UPDATE sessions SET reauthenticated_at=clock_timestamp()-interval '2 hours' "
                    "WHERE user_id=:user"
                ),
                {"user": everyone.alice},
            )
        await holder.commit()
        response = await request
    assert (
        response.json()["error"]["code"]
        == {
            "demoted": "forbidden",
            "revoked": "not_authenticated",
            "reauth": "reauthentication_required",
        }[cause]
    )
    assert await demo.ledger() == before


async def test_budget_roles_csrf_and_first_concurrent_set(
    demo: Demo, everyone: World, other_client: AsyncClient
) -> None:
    owner = await sign_in(other_client, "bob@example.com")
    body = {"operation_id": str(uuid.uuid4()), "amount_usd": "7.125"}
    assert (await other_client.get(demo.budget_url)).status_code == 404
    assert (await other_client.put(demo.budget_url, headers=owner, json=body)).status_code == 404
    assert (
        await demo.client.put(demo.budget_url, headers=demo.headers, json=body)
    ).status_code == 403
    target = f"/api/orgs/{everyone.org_b}/budget"
    assert (await other_client.put(target, json=body)).json()["error"]["code"] == "csrf_invalid"
    a, b = await asyncio.gather(
        *(other_client.put(target, headers=owner, json=body) for _ in range(2))
    )
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert a.json()["operation_revision"] == 1
    assert (
        await other_client.put(target, headers=owner, json={**body, "amount_usd": "7"})
    ).status_code == 409


@pytest.mark.parametrize(
    ("http_status", "approved", "expected"),
    [
        (498, False, "unknown"),
        (503, False, "unknown"),
        (498, True, "pending"),
        (503, True, "pending"),
        (429, False, "failed"),
        (429, True, "pending"),
        (401, False, "failed"),
    ],
)
async def test_retry_classification_survives_requeue(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, http_status: int, approved: bool, expected: str
) -> None:
    snapshot = models_catalog.load_price_snapshot()
    model = snapshot.models[0].model_copy(
        update={"confirmed_free_refusals": (http_status,) if approved else ()}
    )
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: snapshot.model_copy(update={"models": (model,)}),
    )
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    send = await next_send(demo, w)
    demo.reply.append(httpx2.Response(http_status))
    await deliver(demo, w, send)
    row = (await demo.client.get(demo.experiment + "/results")).json()["items"][0]
    assert (row["status"], row["attempts"], row["cost_basis"]) == (
        expected,
        1,
        "zero" if approved else "estimated",
    )
    if expected == "pending":
        await w.requeue()
        new = await demo.take()
        assert await new.initialize()
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            retry = (
                await conn.execute(
                    text(
                        "SELECT next_attempt_at, network_retries, refusal_retries, wait_seconds "
                        "FROM results WHERE id=:id"
                    ),
                    {"id": send.row.id},
                )
            ).one()
            assert (
                retry.next_attempt_at
                and retry.network_retries + retry.refusal_retries == 1
                and retry.wait_seconds == 1
            )
            await conn.execute(
                text("UPDATE results SET next_attempt_at=clock_timestamp() WHERE id=:id"),
                {"id": send.row.id},
            )
        await execute(new, asyncio.Event(), new.fake, demo.runtime)
        assert demo.methods == ["GET", "POST", "POST"]
    else:
        assert demo.methods == ["GET", "POST"]
    assert sum(r[0] == "release" for r in await demo.ledger()) == 1


async def test_ddl_waits_for_uncommitted_financial_history(
    client: AsyncClient, app_engine: AsyncEngine, alembic_config: Config, everyone: World
) -> None:
    from worker_support import wait_for_blocker

    await sign_in(client, "alice@example.com")
    user = str(everyone.alice)
    async with app_engine.connect() as observer, app_engine.begin() as holder, asyncio.timeout(15):
        await holder.execute(SET_ORG, {"v": str(everyone.org_a)})
        await holder.execute(text("SELECT set_config('app.user_id',:user,true)"), {"user": user})
        assert await holder.scalar(text("SELECT count(*) FROM budget_pools")) == 0
        await holder.execute(
            text("INSERT INTO budget_pools(org_id) VALUES (:org)"), {"org": everyone.org_a}
        )
        await holder.execute(
            text("""INSERT INTO budget_ledger(org_id,kind,amount_usd,actor_user_id,
                pool_operation_id,pool_revision)
            VALUES (:org,'pool_set',3,:user,:op,1)"""),
            {"org": everyone.org_a, "user": everyone.alice, "op": uuid.uuid4()},
        )
        attempt = asyncio.create_task(
            anyio.to_thread.run_sync(command.downgrade, alembic_config, "0011")
        )
        await wait_for_blocker(observer, holder)
        await holder.commit()
        with pytest.raises(IntegrityError, match="preserve_financial_history"):
            await attempt
    assert (await client.get(f"/api/orgs/{everyone.org_a}/budget")).json()["pool_revision"] == 1


async def test_terminal_receipt_validates_estimated_failure(demo: Demo) -> None:
    demo.reply.append(httpx2.Response(400, stream=BrokenBody()))
    await demo.launch()
    worker = await demo.take()
    assert await worker.initialize()
    send = await next_send(demo, worker)
    failed = await demo.runtime.adapter.complete(send.row.request, send.secret)
    await worker.record_outcome(send, failed, 1)
    assert await worker.receipt(send, failed)
    events = await demo.ledger()
    assert [r[2] for r in events if r[3] == "estimated"] == [send.row.estimate]
    assert sum(r[0] == "release" for r in events) == 1


@pytest.mark.parametrize("demo", [{"rows": 2}], indirect=True)
async def test_settled_result_is_immutable_for_worker(demo: Demo) -> None:
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    send = await next_send(demo, w)
    await deliver(demo, w, send)
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        changed = await conn.execute(
            text("UPDATE results SET cost_basis='zero', cost_usd=0 WHERE id=:id"),
            {"id": send.row.id},
        )
        assert changed.rowcount == 0
    await deliver(demo, w, await next_send(demo, w))
    page = (await demo.client.get(demo.experiment + "/results")).json()
    assert all(r["cost_basis"] == "measured" for r in page["items"])


async def test_replaced_key_ignores_blocked_get_rejection(
    demo: Demo, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from benchpress_api.providers.base import KeyCheck

    from worker_support import wait_for_blocker

    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text("UPDATE provider_keys SET status='unverified' WHERE org_id=:org"),
            {"org": demo.org},
        )
    send = await next_send(demo, w)
    assert send.key.status == "unverified"

    async def delayed_rejection(_key: object) -> KeyCheck:
        return KeyCheck("rejected")

    monkeypatch.setattr(demo.runtime.adapter, "check_key", delayed_rejection)
    async with app_engine.connect() as observer, app_engine.begin() as holder, asyncio.timeout(12):
        await holder.execute(SET_ORG, {"v": str(demo.org)})
        await holder.execute(
            text("UPDATE provider_keys SET revision=revision+1,status='valid' WHERE id=:id"),
            {"id": send.key.id},
        )
        process = asyncio.create_task(w.verify_key(send, demo.runtime))
        await wait_for_blocker(observer, holder)
        await holder.commit()
        assert await process
    demo.settings.groq_free_revisions |= {(demo.org, send.key.id, send.key.revision + 1)}
    await execute(w, asyncio.Event(), w.fake, demo.runtime)
    assert (await demo.client.get(demo.experiment)).json()["status"] == "completed"
    assert demo.methods == ["GET", "POST"]


@pytest.mark.parametrize("dimension", ["tokens", "requests"])
def test_late_quota_header_cannot_reopen_exhausted_window(
    monkeypatch: pytest.MonkeyPatch, dimension: str
) -> None:
    from benchpress_api.providers.base import RateLimits
    from benchpress_worker import limiter

    clock = [10.0]
    monkeypatch.setattr(limiter, "monotonic", lambda: clock[0])
    entry = PriceSnapshot.model_validate_json(
        (Path(__file__).parents[1] / "fixtures/prices-synthetic.json").read_bytes()
    ).models[0]
    model = entry.model_copy(update={"rpm": 100, "rpd": 100, "tpm": 1000})
    org = uuid.uuid4()
    bucket = limiter.Limiter()
    a, b = (bucket.admit(org, model, 1) for _ in range(2))
    assert isinstance(a, limiter.Permit) and isinstance(b, limiter.Permit)
    for permit, remaining in ((b, 0), (a, 1)):
        limits = (
            RateLimits(remaining_tokens=remaining, reset_tokens="3s")
            if dimension == "tokens"
            else RateLimits(remaining_requests=remaining, reset_requests="3s")
        )
        bucket.settle(org, model.model, permit, None, limits, rate_limited=False)
    assert bucket.admit(org, model, 1) == 3
    clock[0] += 3
    assert isinstance(bucket.admit(org, model, 1), limiter.Permit)


async def test_two_terminal_callbacks_leave_one_charge_and_deleted_id(demo: Demo) -> None:
    await demo.launch()
    w = await demo.take()
    assert await w.initialize()
    send = await next_send(demo, w)
    outcome = await demo.runtime.adapter.complete(send.row.request, send.secret)
    writes = await asyncio.gather(
        w.record_outcome(send, outcome, 1),
        w.record_outcome(send, outcome, 1),
        return_exceptions=True,
    )
    assert (
        sum(x is None for x in writes) == 1 and sum(isinstance(x, LeaseLost) for x in writes) == 1
    )
    before = await demo.ledger()
    assert [r[0] for r in before].count("actual") == [r[0] for r in before].count("release") == 1
    amount = (await demo.client.get(demo.budget_url)).json()
    assert (await demo.client.delete(demo.experiment, headers=demo.headers)).status_code == 204
    demo.settings.groq_launch_enabled = False
    repeat = await demo.client.post(demo.url, json=demo.body, headers=demo.headers)
    assert repeat.status_code == 409 and repeat.json()["error"]["code"] == "conflict"
    assert (
        await demo.client.get(demo.budget_url)
    ).json() == amount and await demo.ledger() == before
    assert demo.methods == ["GET", "POST"]


async def test_two_launches_compete_for_the_last_reservation(demo: Demo) -> None:
    quote = await demo.client.post(demo.url + "/estimate", json=demo.body, headers=demo.headers)
    owner = await sign_in(demo.client, "alice@example.com")
    reserve = format(Decimal(quote.json()["nominal_reserve_usd"]), "f")
    funded = await demo.client.put(
        demo.budget_url,
        headers=owner,
        json={"amount_usd": reserve, "operation_id": str(uuid.uuid4())},
    )
    assert funded.status_code == 200
    responses = await asyncio.gather(
        *(
            demo.client.post(demo.url, json={**demo.body, "id": str(uuid.uuid4())}, headers=owner)
            for _ in range(2)
        )
    )
    assert sorted(response.status_code for response in responses) == [201, 409]
    assert [r[1] for r in await demo.ledger() if r[0] == "reserve"] == ["original"]


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({"retry-after": "61"}, "provider_limit_wait_too_long"),
        (
            {"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "12m"},
            "rate_limit_daily_exhausted",
        ),
    ],
)
async def test_approved_long_rate_limit_closes_without_another_post(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, headers: dict[str, str], code: str
) -> None:
    snapshot = models_catalog.load_price_snapshot()
    model = snapshot.models[0].model_copy(update={"confirmed_free_refusals": (429,)})
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: snapshot.model_copy(update={"models": (model,)}),
    )
    demo.reply.append(httpx2.Response(429, headers=headers))
    await demo.launch()
    w = await demo.take()
    await execute(w, asyncio.Event(), w.fake, demo.runtime)
    assert (await demo.client.get(demo.experiment)).json()["cell"]["error_code"] == code
    assert demo.methods == ["GET", "POST"]
    assert sorted(r[0] for r in await demo.ledger()) == ["pool_set", "release", "reserve"]


async def test_history_zero_after_queued_stop(demo: Demo) -> None:
    await demo.launch()
    assert (await demo.history())["cost"]["state"] == "pending"
    response = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
    assert response.status_code == 200 and response.json()["status"] == "cancelled"
    item = await demo.history()
    assert item["resolved_rows"] == 0 and item["total_rows"] == 1
    assert item["cost"]["state"] == "zero" and Decimal(item["cost"]["nominal_usd"]) == 0
    assert demo.methods == ["GET"]
