"""Matrix admission through FastAPI and the restricted PostgreSQL roles."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
from financial_support import Demo, configure_matrix, estimate_matrix
from financial_support import demo as demo
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from benchpress_api.db import lock_org
from benchpress_api.errors import Conflict
from benchpress_api.repositories import experiments
from benchpress_api.services import models_catalog
from benchpress_api.tenancy import OrgContext

from worker_support import wait_for_blocker
from world import SET_ORG, World, sign_in

pytestmark = pytest.mark.anyio


async def assert_empty(demo: Demo) -> None:
    async with demo.worker.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        for table in (
            "experiments",
            "experiment_cells",
            "job_queue",
            "results",
            "budget_ledger",
            "experiment_checks",
            "check_results",
        ):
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
    selection = dict(await configure_matrix(demo, monkeypatch), checks=[{"kind": "json_valid"}])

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


async def second_project(demo: Demo) -> tuple[str, dict[str, Any]]:
    prefix = demo.budget_url.removesuffix("/budget") + "/projects"

    async def create(url: str, body: dict[str, Any]) -> dict[str, Any]:
        value = await demo.client.post(url, json=body, headers=demo.headers)
        assert value.status_code == 201
        return value.json()

    project = await create(prefix, {"name": "Other project"})
    path = prefix + "/" + project["id"]
    dataset = await create(path + "/datasets", {"name": "Q", "items": [{"q": "question"}]})
    versions = [
        (await create(path + "/prompts", {"name": "Variant", "user_template": "x" * n + "{{q}}"}))[
            "version"
        ]["id"]
        for n in (1, 3)
    ]
    selection = dict(
        dataset_id=dataset["id"],
        models=demo.body["models"],
        prompt_version_ids=versions,
        max_output_tokens=16,
    )
    estimate = await demo.client.post(
        path + "/experiments/estimate", headers=demo.headers, json=selection
    )
    assert estimate.status_code == 200
    return path + "/experiments", dict(
        **selection,
        id=str(uuid.uuid4()),
        name="Other",
        estimate_fingerprint=estimate.json()["fingerprint"],
    )


async def test_two_projects_compete_without_cross_project_inputs(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    selection = await configure_matrix(demo, monkeypatch)
    quote = await estimate_matrix(demo, selection)
    url, other = await second_project(demo)
    for wrong in (
        {"dataset_id": other["dataset_id"]},
        {
            "prompt_version_ids": [
                selection["prompt_version_ids"][0],
                other["prompt_version_ids"][-1],
            ]
        },
    ):
        for endpoint, body in ((demo.url, demo.body), (demo.url + "/estimate", selection)):
            assert (
                await demo.client.post(endpoint, json={**body, **wrong}, headers=demo.headers)
            ).status_code == 404
    await assert_empty(demo)
    owner = await sign_in(demo.client, "alice@example.com")
    assert (
        await demo.client.put(
            demo.budget_url,
            headers=owner,
            json={"operation_id": str(uuid.uuid4()), "amount_usd": quote["nominal_reserve_usd"]},
        )
    ).status_code == 200
    runs = await asyncio.gather(
        demo.client.post(demo.url, headers=owner, json=demo.body),
        demo.client.post(url, headers=owner, json=other),
    )
    assert sorted(r.status_code for r in runs) == [201, 409]
    winner = next(r.json() for r in runs if r.status_code == 201)
    loser = next(r.json() for r in runs if r.status_code == 409)
    assert loser["error"]["code"] == "budget_insufficient"
    assert sum(r[0] == "reserve" for r in await demo.ledger()) == 4
    first = demo.budget_url.removesuffix("/budget") + "/experiments/" + winner["id"]
    assert (await demo.client.post(first + "/cancel", headers=owner)).json()[
        "open_reservations"
    ] == 0
    launch = await demo.client.post(
        url if winner["id"] == demo.body["id"] else demo.url,
        headers=owner,
        json=other if winner["id"] == demo.body["id"] else demo.body,
    )
    assert launch.status_code == 201
    foreign = launch.json()["cells"][0]["id"]
    assert (
        await demo.client.get(first + "/results", params={"cell_id": foreign})
    ).status_code == 404
    await sign_in(demo.client, "bob@example.com")
    assert (
        await demo.client.get(first + "/results", params={"cell_id": winner["cells"][0]["id"]})
    ).status_code == 404


@pytest.mark.parametrize("reason", ["removed", "revoked", "key"])
async def test_matrix_rechecks_access_before_writing(
    demo: Demo,
    monkeypatch: pytest.MonkeyPatch,
    app_engine: AsyncEngine,
    everyone: World,
    reason: str,
) -> None:
    await estimate_matrix(
        demo, dict(await configure_matrix(demo, monkeypatch), checks=[{"kind": "json_valid"}])
    )
    async with app_engine.connect() as observer, app_engine.begin() as hold, asyncio.timeout(15):
        await lock_org(hold, demo.org)
        task = asyncio.create_task(demo.client.post(demo.url, headers=demo.headers, json=demo.body))
        await wait_for_blocker(observer, hold)
        await hold.execute(SET_ORG, {"v": str(demo.org)})
        if reason == "removed":
            await hold.execute(
                text("DELETE FROM memberships WHERE org_id=:org AND user_id=:u"),
                {"org": demo.org, "u": everyone.carol},
            )
        elif reason == "revoked":
            await hold.execute(
                text("UPDATE sessions SET revoked_at=clock_timestamp() WHERE user_id=:u"),
                {"u": everyone.carol},
            )
        else:
            # Keep the catalog enabled, but revoke this exact BYOK revision.
            org, key, revision = next(iter(demo.settings.groq_free_revisions))
            demo.settings.groq_free_revisions = frozenset({(org, key, revision + 1)})
        await hold.commit()
        denied = await task
    assert denied.status_code == {"removed": 404, "revoked": 401, "key": 422}[reason], denied.text
    if reason == "key":
        assert denied.json()["error"]["code"] == "provider_key_unavailable"
    await sign_in(demo.client, "alice@example.com")
    await assert_empty(demo)


async def test_content_caps_only_last_combination_invalid(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    selection = await configure_matrix(demo, monkeypatch)
    demo.settings.rendered_prompt_max_bytes = 11
    await estimate_matrix(demo, selection)
    demo.settings.rendered_prompt_max_bytes = 10

    async def refuse(patch: dict[str, Any], code: str) -> None:
        for path, body in ((demo.url, demo.body), (demo.url + "/estimate", selection)):
            response = await demo.client.post(path, headers=demo.headers, json={**body, **patch})
            assert response.status_code == 422 and response.json()["error"]["code"] == code
        await assert_empty(demo)

    await refuse({}, "run_cap_exceeded")
    demo.settings.rendered_prompt_max_bytes = 11
    await refuse({"max_output_tokens": 129}, "max_output_tokens_too_large")
    missing = await demo.client.post(
        demo.url.removesuffix("/experiments") + "/prompts",
        headers=demo.headers,
        json={"name": "Absent", "user_template": "{{no_such_column}}"},
    )
    await refuse(
        {
            "prompt_version_ids": [
                selection["prompt_version_ids"][0],
                missing.json()["version"]["id"],
            ]
        },
        "prompt_column_missing",
    )
    snapshot = models_catalog.load_price_snapshot()
    second = snapshot.models[1].model_copy(update={"tpm": 15})
    monkeypatch.setattr(
        models_catalog,
        "load_price_snapshot",
        lambda: snapshot.model_copy(update={"models": (snapshot.models[0], second)}),
    )
    await refuse({}, "request_exceeds_tpm")
    second = snapshot.models[1].model_copy(update={"tpm": 16})
    quote = await estimate_matrix(demo, selection)
    assert "estimate_exceeds_tpm" in quote["warnings"]


async def test_multibyte_null_and_repeated_placeholders(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    selection = await configure_matrix(demo, monkeypatch, versions=1)
    root = demo.url.removesuffix("/experiments")
    data = await demo.client.post(
        root + "/datasets",
        headers=demo.headers,
        json={"name": "Symbols", "items": [{"q": chr(0x20AC)}, {"q": None}]},
    )
    selection["dataset_id"] = data.json()["id"]
    prompt = await demo.client.post(
        root + "/prompts",
        headers=demo.headers,
        json={"name": "Repeated", "user_template": "{{q}}{{q}}", "system": chr(0x00E9)},
    )
    selection["prompt_version_ids"].append(prompt.json()["version"]["id"])
    quote = await estimate_matrix(demo, selection)
    # First template: 4,1 bytes. Second: 8,2 bytes. Per call: 512 + bytes + 32.
    assert Decimal(quote["nominal_reserve_usd"]) == Decimal("0.000003") * (4 * 544 + 15)
    assert quote["max_tokens"] == 2 * 18 * (532 + 536)


async def test_priced_deletion_races_replay(demo: Demo, monkeypatch: pytest.MonkeyPatch) -> None:
    await estimate_matrix(demo, await configure_matrix(demo, monkeypatch))
    await demo.launch()
    project = demo.url.removesuffix("/experiments")
    assert (await demo.client.delete(project, headers=demo.headers)).status_code == 409
    stopped = await demo.client.post(demo.experiment + "/cancel", headers=demo.headers)
    assert stopped.json()["open_reservations"] == 0
    before = await demo.ledger()
    assert len(before) == 9
    delete, repeat = await asyncio.gather(
        demo.client.delete(demo.experiment, headers=demo.headers),
        demo.client.post(demo.url, headers=demo.headers, json=demo.body),
    )
    assert delete.status_code == 204
    assert repeat.status_code in {200, 409}
    if repeat.status_code == 200:
        assert repeat.json() == stopped.json()
    assert (await demo.client.get(demo.experiment)).status_code == 404
    assert (
        await demo.client.post(demo.url, headers=demo.headers, json=demo.body)
    ).status_code == 409
    assert await demo.ledger() == before
    assert (await demo.client.delete(project, headers=demo.headers)).status_code == 204
    assert await demo.ledger() == before


async def test_project_members_may_run_each_others_versions_but_not_stop_each_other(
    demo: Demo,
    everyone: World,
    app_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selection = await configure_matrix(demo, monkeypatch)
    project = demo.url.removesuffix("/experiments")
    await estimate_matrix(demo, selection)
    first = await demo.launch()
    cancel = demo.experiment + "/cancel"
    bob = await sign_in(demo.client, "bob@example.com")
    assert (await demo.client.post(cancel, headers=bob)).status_code == 404
    async with app_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(demo.org)})
        await conn.execute(
            text("INSERT INTO memberships(org_id,user_id,role) VALUES(:org,:user,'member')"),
            {"org": demo.org, "user": everyone.bob},
        )
    assert (await demo.client.post(cancel, headers=bob)).status_code == 403
    assert (await demo.client.get(demo.experiment)).json() == first
    for role in ("member", "admin", "owner"):
        if role == "admin":
            async with app_engine.begin() as conn:
                await conn.execute(SET_ORG, {"v": str(demo.org)})
                await conn.execute(
                    text("UPDATE memberships SET role='admin' WHERE org_id=:org AND user_id=:user"),
                    {"org": demo.org, "user": everyone.bob},
                )
        actor = await sign_in(demo.client, "alice@example.com") if role == "owner" else bob
        if role != "member":
            assert (await demo.client.delete(project, headers=actor)).status_code == 409
            assert (await demo.client.post(cancel, headers=actor)).json()["open_reservations"] == 0
        version = selection["prompt_version_ids"][0]
        read = await demo.client.get(project + "/prompt-versions/" + version)
        assert read.json()["version"]["id"] == version
        copy = await demo.client.post(
            project + "/prompts",
            headers=actor,
            json={"name": "Copy", "user_template": read.json()["version"]["user_template"]},
        )
        assert copy.status_code == 201
        demo.headers = actor
        demo.body["id"] = str(uuid.uuid4())
        await estimate_matrix(demo, selection)
        assert (await demo.launch())["open_reservations"] == 4
        if role == "owner":
            assert (
                await demo.client.post(demo.experiment + "/cancel", headers=actor)
            ).status_code == 200
            assert (await demo.client.delete(project, headers=actor)).status_code == 204
        elif role == "member":
            assert (
                await demo.client.post(demo.experiment + "/cancel", headers=actor)
            ).status_code == 200
        else:
            cancel = demo.experiment + "/cancel"
    entries = await demo.ledger()
    assert sum(entry[0] == "reserve" for entry in entries) == 16
    assert sum(entry[0] == "release" for entry in entries) == 16
    assert demo.methods == ["GET"]


@pytest.mark.parametrize("stage", ["body", "calculation"])
async def test_estimate_rechecks_live_session(
    demo: Demo,
    app_engine: AsyncEngine,
    everyone: World,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
) -> None:
    from benchpress_api.services import matrix

    reached, resume = asyncio.Event(), asyncio.Event()
    entered = False
    estimate = matrix.estimate

    async def stream() -> AsyncIterator[bytes]:
        if stage == "body":
            reached.set()
            await resume.wait()
        yield json.dumps(demo.body).encode()

    async def observed(*args: Any, **kwargs: Any) -> matrix.Estimate:
        nonlocal entered
        entered = True
        result = await estimate(*args, **kwargs)
        if stage == "calculation":
            reached.set()
            await resume.wait()
        return result

    monkeypatch.setattr(matrix, "estimate", observed)
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        attempt = group.create_task(
            demo.client.post(
                demo.url + "/estimate",
                content=stream(),
                headers={**demo.headers, "Content-Type": "application/json"},
            )
        )
        await reached.wait()
        async with app_engine.begin() as conn:
            revoked = await conn.execute(
                text("UPDATE sessions SET revoked_at=clock_timestamp() WHERE user_id=:u"),
                {"u": everyone.carol},
            )
            assert revoked.rowcount == 1
        resume.set()
    assert attempt.result().status_code == 401
    assert "fingerprint" not in attempt.result().text
    assert entered == (stage == "calculation")
