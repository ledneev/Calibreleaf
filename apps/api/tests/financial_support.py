"""The offline release gate runs the HTTP API and the worker against PostgreSQL."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from test_groq_completion import response_data

from benchpress_api.providers.base import CompletionResult
from benchpress_api.providers.groq import open_groq
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import models_catalog
from benchpress_api.services.pricing import Prices, PriceSnapshot
from benchpress_worker.fake import Fake
from benchpress_worker.financial import Candidate, FinancialExecution, Runtime, Send
from benchpress_worker.queue import claim

from world import SET_ORG, World, sign_in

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
        (Path(__file__).parent / "fixtures/prices-synthetic.json").read_bytes()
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


async def next_send(demo: Demo, worker: FinancialExecution) -> Send:
    row = await worker.candidate()
    assert isinstance(row, Candidate)
    authorized = await worker.authorize(row, demo.runtime)
    assert authorized
    return authorized


async def deliver(demo: Demo, worker: FinancialExecution, send: Send) -> None:
    result = await demo.runtime.adapter.complete(send.row.request, send.secret)
    if isinstance(result, CompletionResult) and worker.specs:
        send = replace(
            send,
            verdicts=await worker.evaluate(send.row.expected, result.text, result.output_truncated),
        )
    await worker.record_outcome(send, result, 1)


async def expire(demo: Demo, job: uuid.UUID) -> None:
    async with demo.worker.begin() as conn:
        await conn.execute(
            text("UPDATE job_queue SET lease_until=clock_timestamp() WHERE id=:job"), {"job": job}
        )


async def configure_matrix(
    demo: Demo, monkeypatch: pytest.MonkeyPatch, *, versions: int = 2
) -> dict[str, Any]:
    """Synthetic rates and two distinct prompt sizes. The catalog exists only in this test."""
    snapshot = models_catalog.load_price_snapshot()
    models = tuple(
        snapshot.models[0].model_copy(
            update={
                "model": f"offline-{i}",
                "prices": Prices.model_validate(
                    {
                        "input_usd_per_token": f"0.00000{i}",
                        "output_usd_per_token": f"0.00000{2 * i}",
                    }
                ),
            }
        )
        for i in (1, 2)
    )
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: snapshot.model_copy(update={"models": models}),
    )
    ids: list[str] = []
    for i in range(versions):
        created = await demo.client.post(
            demo.url.removesuffix("/experiments") + "/prompts",
            headers=demo.headers,
            json={"name": f"Prompt {i}", "user_template": "x" * (1 + 2 * i) + "{{q}}"},
        )
        assert created.status_code == 201
        ids.append(created.json()["version"]["id"])
    return dict(
        models=[{"provider": "groq", "model": m.model} for m in models],
        prompt_version_ids=ids,
        dataset_id=demo.body["dataset_id"],
        max_output_tokens=16,
    )


async def estimate_matrix(demo: Demo, selection: dict[str, Any]) -> dict[str, Any]:
    response = await demo.client.post(demo.url + "/estimate", json=selection, headers=demo.headers)
    assert response.status_code == 200, response.text
    quote = response.json()
    demo.body = {
        **selection,
        "id": demo.body["id"],
        "name": demo.body["name"],
        "estimate_fingerprint": quote["fingerprint"],
    }
    return quote


async def last_slot(
    demo: Demo,
    start_probe: Callable[[FinancialExecution, FinancialExecution], Awaitable[None]] | None = None,
) -> tuple[FinancialExecution, FinancialExecution]:
    """Two closed siblings, one pending safe retry and one untouched final position."""
    a = None
    active = [await demo.take(), await demo.take()]
    initial: list[Candidate] = []
    for worker in active:
        assert await worker.initialize()
        candidate = await worker.candidate()
        assert isinstance(candidate, Candidate)
        initial.append(candidate)
    if start_probe:
        await start_probe(*active)
    for index in range(4):
        if index < 2:
            w = active[index]
            first = initial[index]
        else:
            w = await demo.take()
            assert await w.initialize()
            first = await w.candidate()
            assert isinstance(first, Candidate)
        async with demo.worker.begin() as conn:
            await conn.execute(SET_ORG, {"v": str(demo.org)})
            await conn.execute(
                text("""
                UPDATE results SET attempts=1, estimated_input_tokens=:tokens,
                row_estimate_usd=:amount, cost_basis='zero', cost_usd=0,
                status=CASE WHEN item_idx=4999 AND :retry THEN 'pending' ELSE 'failed' END,
                network_retries=CASE WHEN item_idx=4999 AND :retry THEN 1 ELSE 0 END
                WHERE org_id=:org AND cell_id=:cell AND item_idx<:stop
            """),
                dict(
                    org=demo.org,
                    cell=w.job.cell_id,
                    tokens=first.input_tokens,
                    amount=first.estimate,
                    retry=index == 2,
                    stop=4999 if index == 3 else 5000,
                ),
            )
        if index < 2:
            assert await w.candidate() is None
        elif index == 2:
            a = w
        else:
            assert a
            return a, w
    raise AssertionError
