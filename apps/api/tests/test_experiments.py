"""Experiments API: launch one cell, read it, cancel it (ADR-0008, ADR-0003).

World in org A: alice owner, carol member. bob is the owner of B only (carol is also a
member of B). The worker does not exist yet: rows and running states are written here
through the worker's own role, the way it will write them.
"""

import asyncio
import re
import uuid
from pathlib import Path
from typing import Any, get_args

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from benchpress_api.models import Experiment, Job
from benchpress_api.models import experiment as models
from benchpress_api.routers import experiments as schemas
from benchpress_api.run_settings import RunSettings
from benchpress_api.services.models_catalog import available_models

from world import SET_ORG, World, sign_in

pytestmark = pytest.mark.anyio

SRC = Path(__file__).resolve().parents[1] / "src" / "benchpress_api"


async def _post(client: AsyncClient, url: str, body: dict[str, Any], h: dict[str, str]) -> Any:
    response = await client.post(url, json=body, headers=h)
    assert response.status_code == 201, response.text
    return response.json()


class Setup:
    """A project of org A with a dataset (column q, three rows) and a prompt using q."""

    def __init__(self, world: World, project: str, dataset: str, version: str) -> None:
        self.world, self.project, self.dataset, self.version = world, project, dataset, version

    def launch_body(self, **changes: Any) -> dict[str, Any]:
        return {
            "id": str(uuid.uuid4()),
            "name": "Run 1",
            "dataset_id": self.dataset,
            "prompt_version_id": self.version,
            "provider": "fake",
            "model": "fake",
            "max_output_tokens": 64,
            **changes,
        }

    @property
    def experiments_url(self) -> str:
        return f"/api/orgs/{self.world.org_a}/projects/{self.project}/experiments"

    def url(self, experiment_id: str, *rest: str) -> str:
        return "/".join([f"/api/orgs/{self.world.org_a}/experiments/{experiment_id}", *rest])


async def make_setup(
    client: AsyncClient, world: World, headers: dict[str, str], template: str = "Q: {{q}}"
) -> Setup:
    org = f"/api/orgs/{world.org_a}"
    name = f"P {uuid.uuid4().hex[:8]}"
    project = (await _post(client, f"{org}/projects", {"name": name}, headers))["id"]
    items = [{"q": f"q{i}", "a": i} for i in range(3)]
    dataset = (
        await _post(
            client, f"{org}/projects/{project}/datasets", {"name": "D", "items": items}, headers
        )
    )["id"]
    prompt = await _post(
        client,
        f"{org}/projects/{project}/prompts",
        {"name": "Pr", "user_template": template},
        headers,
    )
    return Setup(world, project, dataset, prompt["version"]["id"])


async def launch(client: AsyncClient, setup: Setup, h: dict[str, str], **changes: Any) -> Response:
    return await client.post(setup.experiments_url, json=setup.launch_body(**changes), headers=h)


async def _jobs(worker_engine: AsyncEngine) -> list[tuple[Any, ...]]:
    async with worker_engine.connect() as conn:
        rows = await conn.execute(select(Job.org_id, Job.cell_id, Job.state, Job.attempts))
        return [tuple(r) for r in rows]


async def _set_status(worker_engine: AsyncEngine, world: World, experiment_id: str, s: str) -> None:
    """What the worker will do when it claims and finishes a run."""
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_a)})
        await conn.execute(
            update(Experiment).where(Experiment.id == uuid.UUID(experiment_id)).values(status=s)
        )


# --- launch ---------------------------------------------------------------------------


async def test_a_member_launches_and_the_job_is_queued_in_the_same_transaction(
    everyone: World, client: AsyncClient, worker_engine: AsyncEngine
) -> None:
    owner = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, owner)
    member = await sign_in(client, "carol@example.com")

    response = await launch(client, setup, member)

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["status"], body["created_by"], body["total"]) == ("queued", str(everyone.carol), 3)
    assert body["counts"] == {s: 0 for s in get_args(schemas.ResultStatus)}
    cell = body["cell"]
    assert (cell["status"], cell["provider"], cell["model"], cell["max_output_tokens"]) == (
        "queued",
        "fake",
        "fake",
        64,
    )
    assert await _jobs(worker_engine) == [(everyone.org_a, uuid.UUID(cell["id"]), "queued", 0)]
    assert (await client.get(setup.url(body["id"]))).json() == body


async def test_the_same_launch_again_answers_with_the_first_and_queues_nothing(
    everyone: World, client: AsyncClient, worker_engine: AsyncEngine
) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    body = setup.launch_body()

    first = await client.post(setup.experiments_url, json=body, headers=headers)
    again = await client.post(setup.experiments_url, json=body, headers=headers)

    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["cell"]["id"] == first.json()["cell"]["id"]
    assert len(await _jobs(worker_engine)) == 1


async def test_concurrent_repeats_make_one_experiment(
    everyone: World, client: AsyncClient, worker_engine: AsyncEngine
) -> None:
    """The second insert waits on the first one's key and then does nothing."""
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    body = setup.launch_body()

    responses = await asyncio.gather(
        *(client.post(setup.experiments_url, json=body, headers=headers) for _ in range(4))
    )

    assert sorted(r.status_code for r in responses) == [200, 200, 200, 201]
    assert len({r.json()["cell"]["id"] for r in responses}) == 1
    assert len(await _jobs(worker_engine)) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"model": "other"},
        {"max_output_tokens": 65},
        {"dataset_id": "other-dataset"},
        {"prompt_version_id": "other-version"},
    ],
)
async def test_the_id_of_a_different_launch_is_a_conflict(
    everyone: World, client: AsyncClient, worker_engine: AsyncEngine, change: dict[str, Any]
) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    org = f"/api/orgs/{everyone.org_a}/projects/{setup.project}"
    other_dataset = (
        await _post(client, f"{org}/datasets", {"name": "D2", "items": [{"q": "x"}]}, headers)
    )["id"]
    other_version = (
        await _post(client, f"{org}/prompts", {"name": "Pr2", "user_template": "{{q}}"}, headers)
    )["version"]["id"]
    substitutes = {"other-dataset": other_dataset, "other-version": other_version}
    body = setup.launch_body()
    await _post(client, setup.experiments_url, body, headers)

    key, value = next(iter(change.items()))
    response = await client.post(
        setup.experiments_url,
        json={**body, key: substitutes.get(value, value)},
        headers=headers,
    )

    # Replay compares the immutable payload before current catalog eligibility.
    expected = "conflict"
    assert response.json() == {"error": {"code": expected}}
    assert len(await _jobs(worker_engine)) == 1


async def test_another_organizations_experiment_id_cannot_be_reused(
    everyone: World, client: AsyncClient
) -> None:
    alice = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, alice)
    taken = (await launch(client, setup, alice)).json()["id"]
    bob = await sign_in(client, "bob@example.com")
    org_b = f"/api/orgs/{everyone.org_b}"
    project = (await _post(client, f"{org_b}/projects", {"name": "P"}, bob))["id"]
    dataset = (
        await _post(
            client, f"{org_b}/projects/{project}/datasets", {"name": "D", "items": [{"q": 1}]}, bob
        )
    )["id"]
    version = (
        await _post(
            client, f"{org_b}/projects/{project}/prompts", {"name": "P", "user_template": "x"}, bob
        )
    )["version"]["id"]

    response = await client.post(
        f"{org_b}/projects/{project}/experiments",
        json={
            **setup.launch_body(),
            "id": taken,
            "dataset_id": dataset,
            "prompt_version_id": version,
        },
        headers=bob,
    )

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "conflict"}}


async def test_the_dataset_and_prompt_version_must_belong_to_the_experiments_project(
    everyone: World, client: AsyncClient, worker_engine: AsyncEngine
) -> None:
    """rls-migration-reviewer LOW-4: the keys guarantee only the same organization."""
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    other = await make_setup(client, everyone, headers)  # a second project of org A

    for change in ({"dataset_id": other.dataset}, {"prompt_version_id": other.version}):
        response = await launch(client, setup, headers, **change)
        assert response.status_code == 404, change
        assert response.json() == {"error": {"code": "not_found"}}
    assert await _jobs(worker_engine) == []


async def test_another_organizations_project_is_not_found(
    everyone: World, client: AsyncClient
) -> None:
    alice = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, alice)
    bob = await sign_in(client, "bob@example.com")

    outsider = await launch(client, setup, bob)
    own_org = await client.post(
        f"/api/orgs/{everyone.org_b}/projects/{setup.project}/experiments",
        json=setup.launch_body(),
        headers=bob,
    )

    assert (outsider.status_code, own_org.status_code) == (404, 404)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"provider": "groq"}, "model_unavailable"),
        ({"model": "gpt"}, "model_unavailable"),
        (
            {"max_output_tokens": RunSettings().max_output_tokens_cap + 1},
            "max_output_tokens_too_large",
        ),
    ],
)
async def test_what_cannot_run_is_refused(
    everyone: World, client: AsyncClient, change: dict[str, Any], code: str
) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)

    response = await launch(client, setup, headers, **change)

    assert response.status_code == 422
    assert response.json() == {"error": {"code": code}}


async def test_the_cap_itself_is_allowed(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)

    response = await launch(
        client, setup, headers, max_output_tokens=RunSettings().max_output_tokens_cap
    )

    assert response.status_code == 201


async def test_every_prompt_variable_must_be_a_dataset_column(
    everyone: World, client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers, template="{{q}} {{answer}}")

    response = await launch(client, setup, headers)

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "prompt_column_missing"}}


# --- read -------------------------------------------------------------------------------


async def test_rows_and_counts_as_the_worker_writes_them(
    everyone: World, client: AsyncClient, worker_engine: AsyncEngine
) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    body = (await launch(client, setup, headers)).json()
    cell = uuid.UUID(body["cell"]["id"])
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(everyone.org_a)})
        await conn.execute(
            text(
                "insert into results (org_id, cell_id, dataset_id, item_idx, status,"
                " output_text, input_tokens, output_tokens, latency_ms)"
                " select org_id, :cell, dataset_id, idx,"
                " case when idx = 0 then 'succeeded' else 'pending' end,"
                " case when idx = 0 then 'echo' end, 3, 1, 12"
                " from dataset_items where dataset_id = :dataset"
            ),
            {"cell": cell, "dataset": uuid.UUID(setup.dataset)},
        )

    page = (await client.get(setup.url(body["id"], "results"), params={"limit": 2})).json()

    assert page["experiment"]["counts"]["succeeded"] == 1
    assert page["experiment"]["counts"]["pending"] == 2
    assert [r["item_idx"] for r in page["items"]] == [0, 1]
    assert page["items"][0] | {"started_at": None, "finished_at": None} == {
        "evaluation_state": None,
        "check_results": [],
        "nominal_cost_usd": "0",
        "cost_basis": "fake",
        "row_estimate_usd": None,
        "estimated_input_tokens": None,
        "cached_input_tokens": None,
        "reasoning_tokens": None,
        "price_table_version": None,
        "prices": None,
        "request_id": None,
        "empty_truncated": None,
        "timings": None,
        "http_status": None,
        "item_idx": 0,
        "status": "succeeded",
        "attempts": 0,
        "output_text": "echo",
        "output_truncated": False,
        "finish_reason": None,
        "input_tokens": 3,
        "output_tokens": 1,
        "latency_ms": 12,
        "error_code": None,
        "started_at": None,
        "finished_at": None,
    }


async def test_another_organization_cannot_read_an_experiment(
    everyone: World, client: AsyncClient
) -> None:
    alice = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, alice)
    experiment_id = (await launch(client, setup, alice)).json()["id"]
    await sign_in(client, "bob@example.com")

    for url in (setup.url(experiment_id), setup.url(experiment_id, "results")):
        assert (await client.get(url)).status_code == 404
    in_own_org = await client.get(f"/api/orgs/{everyone.org_b}/experiments/{experiment_id}")
    assert in_own_org.status_code == 404


# --- cancel -----------------------------------------------------------------------------


async def test_a_queued_experiment_is_cancelled_at_once(
    everyone: World, client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    experiment_id = (await launch(client, setup, headers)).json()["id"]

    response = await client.post(setup.url(experiment_id, "cancel"), headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["cell"]["status"]) == ("cancelled", "cancelled")
    assert body["finished_at"] is not None


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("running", "cancelling"),
        # Compare-and-set: nothing moves a finished or already stopping run.
        ("cancelling", "cancelling"),
        ("completed", "completed"),
        ("completed_with_errors", "completed_with_errors"),
        ("failed", "failed"),
        ("cancelled", "cancelled"),
    ],
)
async def test_cancel_moves_only_a_running_experiment(
    everyone: World,
    client: AsyncClient,
    worker_engine: AsyncEngine,
    before: str,
    after: str,
) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    experiment_id = (await launch(client, setup, headers)).json()["id"]
    await _set_status(worker_engine, everyone, experiment_id, before)

    first = await client.post(setup.url(experiment_id, "cancel"), headers=headers)
    second = await client.post(setup.url(experiment_id, "cancel"), headers=headers)

    assert first.status_code == second.status_code == 200
    assert first.json()["status"] == second.json()["status"] == after
    # The cell is the worker's to stop once it runs.
    assert first.json()["cell"]["status"] == "queued"


@pytest.mark.parametrize(
    ("author", "canceller", "allowed"),
    [
        ("carol", "carol", True),  # a member, their own
        ("alice", "carol", False),  # a member, someone else's
        ("carol", "alice", True),  # the owner, anyone's
    ],
)
async def test_the_author_or_an_admin_cancels(
    everyone: World, client: AsyncClient, author: str, canceller: str, allowed: bool
) -> None:
    owner = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, owner)
    headers = await sign_in(client, f"{author}@example.com")
    experiment_id = (await launch(client, setup, headers)).json()["id"]
    headers = await sign_in(client, f"{canceller}@example.com")

    response = await client.post(setup.url(experiment_id, "cancel"), headers=headers)

    if allowed:
        assert response.json()["status"] == "cancelled"
    else:
        assert response.status_code == 403
        assert response.json() == {"error": {"code": "forbidden"}}
        assert (await client.get(setup.url(experiment_id))).json()["status"] == "queued"


async def test_cancel_needs_the_csrf_token(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    experiment_id = (await launch(client, setup, headers)).json()["id"]

    response = await client.post(setup.url(experiment_id, "cancel"))

    assert response.status_code == 403
    assert (await client.get(setup.url(experiment_id))).json()["status"] == "queued"


# --- deleting what experiments use --------------------------------------------------------


async def test_a_dataset_in_use_cannot_be_deleted(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    await launch(client, setup, headers)
    url = f"/api/orgs/{everyone.org_a}/datasets/{setup.dataset}"

    response = await client.delete(url, headers=headers)

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "dataset_in_use"}}
    assert (await client.get(url)).status_code == 200


def test_the_dataset_service_is_the_only_code_that_deletes_a_dataset() -> None:
    """The cascade from datasets to experiments exists for the project delete; the check
    in services/datasets.py `delete` is what protects runs (migration 0009). A second
    delete path would skip it."""
    deleters = {
        p.relative_to(SRC).as_posix()
        for p in SRC.rglob("*.py")
        if re.search(r"delete\(\s*Dataset\b", p.read_text(encoding="utf-8"))
    }
    callers = {
        p.relative_to(SRC).as_posix()
        for p in SRC.rglob("*.py")
        if re.search(r"\bdatasets\.delete_one\(", p.read_text(encoding="utf-8"))
    }
    service = (SRC / "services" / "datasets.py").read_text(encoding="utf-8")

    assert deleters == {"repositories/datasets.py"}
    assert callers == {"services/datasets.py"}
    body = service.split("async def delete(", 1)[1]
    assert body.index("get_for_update") < body.index("dataset_has_experiments")
    assert body.index("dataset_has_experiments") < body.index("datasets.delete_one(")


async def test_deleting_a_project_removes_its_experiments_and_jobs(
    everyone: World, client: AsyncClient, worker_engine: AsyncEngine
) -> None:
    headers = await sign_in(client, "alice@example.com")
    setup = await make_setup(client, everyone, headers)
    experiment_id = (await launch(client, setup, headers)).json()["id"]
    await client.post(setup.url(experiment_id, "cancel"), headers=headers)

    response = await client.delete(
        f"/api/orgs/{everyone.org_a}/projects/{setup.project}", headers=headers
    )

    assert response.status_code == 204
    assert (await client.get(setup.url(experiment_id))).status_code == 404
    assert await _jobs(worker_engine) == []


async def test_a_member_cannot_delete_others_runs_through_their_own_project(
    everyone: World, client: AsyncClient
) -> None:
    """Plan review M4: the rule of project_has_foreign_datasets, for experiments."""
    carol = await sign_in(client, "carol@example.com")
    setup = await make_setup(client, everyone, carol)  # carol's project, dataset, prompt
    alice = await sign_in(client, "alice@example.com")
    await launch(client, setup, alice)  # alice's experiment in it
    carol = await sign_in(client, "carol@example.com")

    response = await client.delete(
        f"/api/orgs/{everyone.org_a}/projects/{setup.project}", headers=carol
    )

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "project_has_foreign_runs"}}


async def test_a_member_deletes_their_own_project_with_their_own_runs(
    everyone: World, client: AsyncClient
) -> None:
    carol = await sign_in(client, "carol@example.com")
    setup = await make_setup(client, everyone, carol)
    experiment_id = (await launch(client, setup, carol)).json()["id"]
    await client.post(setup.url(experiment_id, "cancel"), headers=carol)

    response = await client.delete(
        f"/api/orgs/{everyone.org_a}/projects/{setup.project}", headers=carol
    )

    assert response.status_code == 204


# --- models -------------------------------------------------------------------------------


async def test_development_offers_the_fake_model(alice: World, client: AsyncClient) -> None:
    await sign_in(client, "alice@example.com")

    response = await client.get("/api/models")

    assert response.json() == [
        {
            "provider": "fake",
            "model": "fake",
            "max_output_tokens": RunSettings().max_output_tokens_cap,
        }
    ]


def test_production_offers_no_model_yet() -> None:
    assert available_models("prod") == []


async def test_models_need_a_session(alice: World, client: AsyncClient) -> None:
    assert (await client.get("/api/models")).status_code == 401


def test_the_api_statuses_are_the_database_ones() -> None:
    """The Literal types of the API repeat the CHECK sets of migration 0009."""
    assert get_args(schemas.ExperimentStatus) == models.EXPERIMENT_STATUSES
    assert get_args(schemas.CellStatus) == models.CELL_STATUSES
    assert get_args(schemas.ResultStatus) == models.RESULT_STATUSES
    assert get_args(schemas.CellErrorCode) == models.CELL_ERROR_CODES
    assert get_args(schemas.ResultErrorCode) == models.RESULT_ERROR_CODES


@pytest.mark.parametrize("cells", [1, 2])
async def test_project_history_keyset_filters_and_access(
    cells: int,
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    owner = await sign_in(client, "alice@example.com")
    member = await sign_in(other_client, "carol@example.com")
    setup = await make_setup(client, everyone, owner)
    sibling = await make_setup(client, everyone, owner)
    bob = await sign_in(client, "bob@example.com")
    foreign = await make_setup(client, replace(everyone, org_a=everyone.org_b), bob)
    assert (await launch(client, foreign, bob)).status_code == 201
    owner = await sign_in(client, "alice@example.com")
    monkeypatch.setattr(schemas, "utc_now", lambda: datetime(2026, 12, 10, tzinfo=UTC))
    assert (await launch(client, sibling, owner, name="Wrong project")).status_code == 201

    versions = [setup.version]
    if cells > 1:
        prompt = await _post(
            client,
            setup.experiments_url.removesuffix("/experiments") + "/prompts",
            {"name": "Another", "user_template": "Again {{q}}"},
            owner,
        )
        versions.append(prompt["version"]["id"])
    expected: list[str] = []
    for user, headers, name in [
        (client, owner, "alpha"),
        (other_client, member, "ALPHA %_!"),
        (client, owner, "alpha tail"),
    ]:
        if cells == 1:
            response = await launch(user, setup, headers, name=name)
        else:
            response = await user.post(
                setup.experiments_url,
                headers=headers,
                json={
                    "id": str(uuid.uuid4()),
                    "dataset_id": setup.dataset,
                    "name": name,
                    "models": [{"provider": "fake", "model": "fake"}],
                    "prompt_version_ids": versions,
                    "max_output_tokens": 64,
                },
            )
        assert response.status_code == 201, response.text
        expected.append(response.json()["id"])
    expected.sort(reverse=True)

    reads: list[str] = []
    saw_history_select, removed_member = asyncio.Event(), asyncio.Event()
    pause_history = False
    execute = AsyncSession.execute

    async def observe(self: AsyncSession, statement: Any, *args: Any, **kwargs: Any) -> Any:
        sql = str(statement)
        if "FROM experiments" in sql or "budget_ledger" in sql or "FROM results" in sql:
            reads.append(sql)
            if pause_history and "FROM experiments" in sql:
                saw_history_select.set()
                await removed_member.wait()
        return await execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", observe)
    first = await other_client.get(setup.experiments_url, params={"limit": 1})
    assert first.status_code == 200, first.text
    assert len(reads) == 1
    assert first.headers["cache-control"] == "no-store"
    reads.clear()
    wide = await other_client.get(setup.experiments_url, params={"limit": 3})
    assert wide.status_code == 200 and [x["id"] for x in wide.json()["items"]] == expected
    assert len(reads) == 1
    page = first.json()
    assert page["prev_cursor"] is None
    ids: list[str] = []
    while True:
        (item,) = page["items"]
        ids.append(item["id"])
        assert (item["status"], item["resolved_rows"], item["total_rows"]) == (
            "queued",
            0,
            3 * cells,
        )
        assert item["cell_count"] == item["version_count"] == cells
        assert item["model_count"] == 1 and item["model"] == item["provider"] == "fake"
        assert item["cost"]["state"] == "fake"
        assert set(item) == {
            "id",
            "name",
            "status",
            "created_at",
            "dataset_id",
            "dataset_name",
            "author",
            "provider",
            "model",
            "models",
            "model_count",
            "version_count",
            "cell_count",
            "open_reservations",
            "unstarted_rows",
            "dataset_rows",
            "resolved_rows",
            "total_rows",
            "cost",
        }
        if not page["next_cursor"]:
            break
        next_page = await other_client.get(
            setup.experiments_url, params={"limit": 1, "after": page["next_cursor"]}
        )
        assert next_page.status_code == 200, next_page.text
        page = next_page.json()
    assert ids == expected
    for run_id in reversed(expected[:-1]):
        prev_page = await other_client.get(
            setup.experiments_url, params={"limit": 1, "before": page["prev_cursor"]}
        )
        assert prev_page.status_code == 200, prev_page.text
        page = prev_page.json()
        assert [x["id"] for x in page["items"]] == [run_id]
    assert page["prev_cursor"] is None

    listing = await client.get(
        setup.experiments_url,
        params={"q": "alpha %_!", "status": "queued", "dataset_id": setup.dataset},
    )
    assert listing.status_code == 200, listing.text
    (item,) = listing.json()["items"]
    assert item["name"] == "ALPHA %_!"
    assert item["author"] == {"kind": "member", "label": "carol@example.com"}
    that_run = item["id"]
    mine = await other_client.get(setup.experiments_url, params={"q": "%_!"})
    assert mine.json()["items"][0]["author"] == {"kind": "self", "label": None}

    assert (
        await client.get(setup.experiments_url, params={"dataset_id": sibling.dataset})
    ).status_code == 404
    assert (
        await client.get(setup.experiments_url, params={"dataset_id": foreign.dataset})
    ).status_code == 404
    assert (await client.get(foreign.experiments_url)).status_code == 404
    assert (
        await client.get(setup.experiments_url.replace(setup.project, foreign.project))
    ).status_code == 404
    for params in [
        {"q": "tail", "after": first.json()["next_cursor"]},
        {"after": "broken"},
        {"after": "broken", "before": "broken"},
        {"after": "a" * 257},
        {"limit": 51},
    ]:
        assert (await client.get(setup.experiments_url, params=params)).status_code == 422
    assert (await client.get(setup.experiments_url, params={"status": "failed"})).json()[
        "items"
    ] == []

    pause_history = True
    in_flight = asyncio.create_task(other_client.get(setup.experiments_url))
    try:
        async with asyncio.timeout(10):
            await saw_history_select.wait()
            removed = await client.delete(
                f"/api/orgs/{everyone.org_a}/members/{everyone.carol}", headers=owner
            )
            assert removed.status_code == 204, removed.text
            removed_member.set()
            assert (await in_flight).status_code == 404
    finally:
        if not in_flight.done():
            in_flight.cancel()
            await asyncio.gather(in_flight, return_exceptions=True)
    pause_history = False
    assert (await other_client.get(setup.experiments_url)).status_code == 404
    after = await client.get(setup.experiments_url)
    assert after.status_code == 200 and "carol@example.com" not in after.text
    former = next(x for x in after.json()["items"] if x["id"] == that_run)
    assert former["author"] == {"kind": "former_member", "label": None}
