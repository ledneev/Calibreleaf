"""Matrix admission through FastAPI and the restricted PostgreSQL roles."""

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import pytest
from financial_support import Demo, configure_matrix, estimate_matrix
from financial_support import demo as demo
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.errors import Conflict
from benchpress_api.repositories import experiments
from benchpress_api.services import models_catalog
from benchpress_api.tenancy import OrgContext

from world import SET_ORG, sign_in

pytestmark = pytest.mark.anyio


async def assert_empty(demo: Demo) -> None:
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        for table in ("experiments", "experiment_cells", "job_queue", "results", "budget_ledger"):
            extra = " AND kind <> 'pool_set'" if table == "budget_ledger" else ""
            assert (
                await conn.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE org_id=:org{extra}"),
                    {"org": demo.org},
                )
                == 0
            )
    assert (await demo.client.get(demo.experiment)).status_code == 404
    assert demo.methods == ["GET"]


@pytest.mark.parametrize("demo", [{"rows": 50}], indirect=True)
async def test_matrix_reservation_and_replay(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    selection = await configure_matrix(demo, monkeypatch)
    quote = await estimate_matrix(demo, selection)
    assert (quote["rows"], quote["cell_count"], quote["base_calls"]) == (50, 4, 200)
    assert (quote["row_authorization_cap"], quote["max_calls"], quote["max_tokens"]) == (
        9,
        1800,
        968400,
    )
    assert sorted(Decimal(c["nominal_reserve_usd"]) for c in quote["cells"]) == [
        Decimal(s) for s in ("0.02765", "0.02775", "0.05530", "0.05550")
    ]
    assert {c["max_calls"] for c in quote["cells"]} == {450}
    assert Decimal(quote["nominal_reserve_usd"]) == Decimal("0.16620")
    await assert_empty(demo)
    reverse = {
        **selection,
        "models": selection["models"][::-1],
        "prompt_version_ids": selection["prompt_version_ids"][::-1],
    }
    assert await estimate_matrix(demo, reverse) == quote
    results = await asyncio.gather(
        *[
            demo.client.post(demo.url, headers=demo.headers, json={**demo.body, **payload})
            for payload in (selection, reverse, selection)
        ]
    )
    assert sorted(r.status_code for r in results) == [200, 200, 201]
    run = results[0].json()
    assert all(r.json() == run for r in results)
    assert run["cell"] is None and run["total"] == 200 and run["dataset_rows"] == 50
    assert run["resolved_rows"] == run["unstarted_rows"] == 0 and run["open_reservations"] == 4
    ids = {uuid.UUID(c["id"]) for c in run["cells"]}
    assert len(ids) == 4
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        check = await conn.execute(
            text("""SELECT c.id,c.reservation_id,c.snapshot,
              c.reserved_usd,l.amount_usd,j.state FROM experiment_cells c JOIN budget_ledger l
              ON (l.org_id,l.experiment_id,l.cell_id,l.id)=(c.org_id,c.experiment_id,c.id,
                  c.reservation_id) JOIN job_queue j ON j.cell_id=c.id AND j.org_id=c.org_id
              WHERE c.org_id=:org AND c.experiment_id=:eid AND l.subtype='original'"""),
            {"org": demo.org, "eid": uuid.UUID(run["id"])},
        )
        rows = check.all()
        assert len(rows) == len({r.reservation_id for r in rows}) == 4
        assert {r.id for r in rows} == ids
        assert all(
            r.reserved_usd == r.amount_usd
            and r.state == "queued"
            and r.snapshot["experiment_max_calls"] == 1800
            and r.snapshot["experiment_max_tokens"] == 968400
            for r in rows
        )
        assert not await conn.scalar(text("SELECT count(*) FROM results"))
    assert [r[0] for r in await demo.ledger()].count("reserve") == 4
    history = await demo.history()
    assert (history["model_count"], history["version_count"], history["total_rows"]) == (2, 2, 200)
    demo.settings.groq_launch_enabled = False
    repeat = await demo.client.post(
        demo.url, headers=demo.headers, json={**demo.body, "name": "Other"}
    )
    assert repeat.status_code == 200 and repeat.json() == run
    for changes in ({"max_output_tokens": 15}, {"prompt_version_ids": [str(uuid.uuid4())]}):
        conflict = await demo.client.post(
            demo.url, headers=demo.headers, json={**demo.body, **changes}
        )
        assert conflict.status_code == 409
    for _ in range(2):
        stop = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
        assert stop.json()["status"] == "cancelled"
        assert stop.json()["open_reservations"] == 0
        assert stop.json()["resolved_rows"] == 0 and stop.json()["unstarted_rows"] == 200
    assert [r[0] for r in await demo.ledger()].count("release") == 4
    assert (await demo.history())["cost"]["state"] == "zero"
    assert (await demo.client.delete(demo.experiment, headers=demo.headers)).status_code == 204
    assert (
        await demo.client.post(demo.url, headers=demo.headers, json=demo.body)
    ).status_code == 409


@pytest.mark.parametrize("demo", [{"rows": 50}], indirect=True)
async def test_exact_budget_storage_and_last_insert_rollback(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    selection = await configure_matrix(demo, monkeypatch)

    async def set_pool(amount: str) -> None:
        headers = await sign_in(demo.client, "alice@example.com")
        response = await demo.client.put(
            demo.budget_url,
            headers=headers,
            json=dict(operation_id=str(uuid.uuid4()), amount_usd=amount),
        )
        assert response.status_code == 200
        demo.headers = await sign_in(demo.client, "carol@example.com")

    async def reject(code: str) -> None:
        await estimate_matrix(demo, selection)
        response = await demo.client.post(demo.url, headers=demo.headers, json=demo.body)
        assert response.status_code == 409 and response.json()["error"]["code"] == code
        await assert_empty(demo)

    await set_pool("0.166199999999")
    await reject("budget_insufficient")
    await set_pool("0.166200000000")
    demo.settings.org_storage_quota_bytes = 3276799
    await reject("storage_quota_exceeded")
    demo.settings.org_storage_quota_bytes += 1
    enqueue = experiments.enqueue
    attempts: list[uuid.UUID] = []

    async def fail_last(db: AsyncSession, ctx: OrgContext, cell_id: uuid.UUID) -> None:
        attempts.append(cell_id)
        await enqueue(db, ctx, cell_id)
        if len(attempts) == 4:
            raise Conflict

    with monkeypatch.context() as patch:
        patch.setattr(experiments, "enqueue", fail_last)
        await reject("conflict")
        assert len(set(attempts)) == 4
    await demo.launch()
    budget = (await demo.client.get(demo.budget_url)).json()
    assert Decimal(budget["available_usd"]) == 0
    assert Decimal(budget["open_reserved_usd"]) == Decimal("0.1662")


async def test_invalid_matrix_is_all_or_nothing(
    demo: Demo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selection = await configure_matrix(demo, monkeypatch, versions=6)
    demo.settings.max_calls_per_experiment = 12
    quote = await estimate_matrix(demo, selection)
    assert quote["cell_count"] == quote["base_calls"] == quote["max_calls"] == 12
    assert quote["max_tokens"] == 12 * (512 + 19 + 16)
    models = selection["models"]
    versions = selection["prompt_version_ids"]
    bad: list[dict[str, Any]] = [
        {"models": []},
        {"prompt_version_ids": []},
        {"models": [models[0], models[0]]},
        {"prompt_version_ids": versions[:1] * 2},
        {"provider": "groq"},
        {"models": [models[0], dict(provider="fake", model="fake")]},
        {"models": [*models, dict(provider="groq", model="not-available")]},
        {"prompt_version_ids": [*versions, str(uuid.uuid4())]},
        {"prompt_version_ids": [str(uuid.uuid4()) for _ in range(13)]},
        {"max_output_tokens": 129},
        {"max_output_tokens": True},
    ]
    for change in bad:
        for path, body in ((demo.url, demo.body), (demo.url + "/estimate", selection)):
            response = await demo.client.post(path, json={**body, **change}, headers=demo.headers)
            assert response.status_code == 422
    demo.settings.max_calls_per_experiment = 11
    for path, body in ((demo.url, demo.body), (demo.url + "/estimate", selection)):
        response = await demo.client.post(path, json=body, headers=demo.headers)
        assert response.json()["error"]["code"] == "run_cap_exceeded"
    demo.settings.max_calls_per_experiment = 20_000
    demo.settings.max_cells_per_experiment = 11
    assert (
        await demo.client.post(demo.url, json=demo.body, headers=demo.headers)
    ).status_code == 422
    await assert_empty(demo)


async def test_stale_price_fingerprint_and_shared_model_window(
    demo: Demo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selection = await configure_matrix(demo, monkeypatch)
    snapshot = models_catalog.load_price_snapshot()
    first = snapshot.models[0].model_copy(update={"tpd": 200, "rpd": 1, "rpm": 1})
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: snapshot.model_copy(update={"models": (first, snapshot.models[1])}),
    )
    quote = await estimate_matrix(demo, selection)
    assert quote["estimated_seconds"] == 120
    assert {"estimate_exceeds_rpd", "estimate_exceeds_tpd"} <= set(quote["warnings"])
    one = {
        **selection,
        "models": selection["models"][:1],
        "prompt_version_ids": selection["prompt_version_ids"][:1],
    }
    await estimate_matrix(demo, one)
    for fingerprint in (None, "0" * 64):
        invalid = {**demo.body, "estimate_fingerprint": fingerprint}
        assert (
            await demo.client.post(demo.url, json=invalid, headers=demo.headers)
        ).status_code == 409
    monkeypatch.setattr(models_catalog, "load_price_snapshot", lambda: snapshot)
    assert (
        await demo.client.post(demo.url, json=demo.body, headers=demo.headers)
    ).status_code == 409
    await assert_empty(demo)
    await estimate_matrix(demo, one)
    assert (await demo.launch())["cell"] is not None
