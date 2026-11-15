"""Datasets API: upload with limits checked before parsing, list, items, delete (R9, R10, R13).

World in org A: alice owner, carol member. bob is the owner of B only.
"""

import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, cast

import anyio
import pytest
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute, iter_route_contexts
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.main import create_app
from benchpress_api.models import Dataset, Membership
from benchpress_api.routers import datasets as datasets_router
from benchpress_api.settings import Settings

from world import World, set_role, sign_in

pytestmark = pytest.mark.anyio

ITEMS: list[dict[str, Any]] = [
    {"question": "2+2?", "expected": "4", "weight": 1, "hard": False},
    {"question": "Capital of France?", "expected": "Paris", "score": 0.5, "note": None},
]


def org(world: World, *rest: str) -> str:
    return "/".join([f"/api/orgs/{world.org_a}", *rest])


async def new_project(
    client: AsyncClient, world: World, headers: dict[str, str], name: str = "P"
) -> str:
    response = await client.post(org(world, "projects"), json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def upload(
    client: AsyncClient,
    world: World,
    headers: dict[str, str],
    project_id: str,
    name: str = "Golden set",
    items: list[dict[str, Any]] | None = None,
) -> Response:
    return await client.post(
        org(world, "projects", project_id, "datasets"),
        json={"name": name, "items": ITEMS if items is None else items},
        headers=headers,
    )


async def test_upload_list_and_read_items(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "carol@example.com")  # members upload
    project = await new_project(client, everyone, headers)

    response = await upload(client, everyone, headers, project)

    assert response.status_code == 201, response.text
    dataset = response.json()
    assert (dataset["row_count"], dataset["created_by"]) == (2, str(everyone.carol))
    # Union of keys, in first-seen order.
    assert dataset["columns"] == ["question", "expected", "weight", "hard", "score", "note"]
    listed = (await client.get(org(everyone, "projects", project, "datasets"))).json()
    assert [d["id"] for d in listed] == [dataset["id"]]
    page = (await client.get(org(everyone, "datasets", dataset["id"], "items"))).json()
    # Types survive the round trip: false stays false, null stays null, 1 stays 1.
    assert page["items"] == ITEMS
    assert page["dataset"] == dataset


async def test_items_are_paged_in_upload_order(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, headers)
    items = [{"n": i} for i in range(7)]
    dataset = (await upload(client, everyone, headers, project, items=items)).json()
    url = org(everyone, "datasets", dataset["id"], "items")

    page = (await client.get(url, params={"offset": 2, "limit": 3})).json()

    assert (page["offset"], page["items"]) == (2, [{"n": 2}, {"n": 3}, {"n": 4}])
    assert (await client.get(url, params={"limit": 101})).status_code == 422
    assert (await client.get(url, params={"offset": -1})).status_code == 422
    # Security review of PR #12, L1: beyond int8 the database rejected it with a 500.
    assert (await client.get(url, params={"offset": 2**63})).status_code == 422
    assert (await client.get(url, params={"offset": 10**6})).json()["items"] == []


@pytest.mark.parametrize(
    ("items", "reason"),
    [
        ([], "no_items"),
        ({"a": 1}, "items_not_a_list"),
        ([{"nested": {"a": 1}}], "nested_value"),  # scalars only
        ([{"list": [1, 2]}], "nested_value"),
        ([{"": "empty column name"}], "invalid_column_name"),
        ([{"x" * 101: "column name too long"}], "invalid_column_name"),
        ([{"bidi\u202e": "invisible character in a column name"}], "invalid_column_name"),
        (["not an object"], "item_not_an_object"),
    ],
)
async def test_shape_errors_have_a_reason(
    everyone: World, client: AsyncClient, items: Any, reason: str
) -> None:
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, headers)

    response = await upload(client, everyone, headers, project, items=items)

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_dataset", "reason": reason}}


async def test_invalid_name_is_a_bounded_validation_error(
    everyone: World, client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, headers)

    response = await upload(client, everyone, headers, project, name="   ")

    assert response.status_code == 422
    assert [e["loc"] for e in response.json()["detail"]] == [["body", "name"]]


async def test_many_invalid_items_fail_at_the_first_one(
    everyone: World, client: AsyncClient
) -> None:
    # Security review of PR #12, H1: one error per value made a 1 MB body produce a
    # 74 MB response and a 10 MB body crash the process. Now the first problem ends it.
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, headers)

    bad: list[dict[str, Any]] = [{"a": []}] * 9_000  # under the row limit
    response = await upload(client, everyone, headers, project, items=bad)

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_dataset", "reason": "nested_value"}}
    assert len(response.content) < 200


@pytest.fixture
async def limited(
    alice: World, make_client: Callable[..., Awaitable[AsyncClient]]
) -> tuple[AsyncClient, dict[str, str], str]:
    """A client of an app with tiny dataset limits, signed in as alice, with a project."""
    client = await make_client(
        dataset_max_bytes=2000,
        dataset_max_rows=3,
        dataset_max_columns=2,
        dataset_max_value_chars=10,
    )
    headers = await sign_in(client, "alice@example.com")
    return client, headers, await new_project(client, alice, headers)


@pytest.mark.parametrize(
    ("items", "reason"),
    [
        ([{"a": 1}] * 4, "too_many_rows"),
        ([{"a": 1, "b": 2}, {"c": 3}], "too_many_columns"),
        ([{"a": "x" * 11}], "value_too_long"),
        ([{"a": "nul\x00inside"}], "invalid_unicode"),
    ],
)
async def test_limits_have_a_reason(
    alice: World,
    limited: tuple[AsyncClient, dict[str, str], str],
    items: list[dict[str, Any]],
    reason: str,
) -> None:
    client, headers, project = limited

    response = await upload(client, alice, headers, project, items=items)

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_dataset", "reason": reason}}


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b'{"name": "n", "items": [{"a": NaN}]}', "non_finite_number"),
        (b'{"name": "n", "items": [{"a": 1e999}]}', "non_finite_number"),
        (b'{"name": "n", "items": [', "not_json"),
        # Security review of PR #12, M2: valid JSON escapes that Postgres cannot store.
        (b'{"name": "n", "items": [{"a": "x\\ud800y"}]}', "invalid_unicode"),
        (b'{"name": "n", "items": [{"k\\udfff": 1}]}', "invalid_unicode"),
        (b'{"name": "n", "items": [{"a": "\\u0000"}]}', "invalid_unicode"),
        (b"\xff\xfe", "not_json"),
    ],
)
async def test_raw_bodies_postgres_cannot_store(
    alice: World, limited: tuple[AsyncClient, dict[str, str], str], raw: bytes, reason: str
) -> None:
    client, headers, project = limited

    response = await client.post(
        org(alice, "projects", project, "datasets"),
        content=raw,
        headers={**headers, "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_dataset", "reason": reason}}


async def test_row_count_is_checked_before_any_item(
    alice: World, limited: tuple[AsyncClient, dict[str, str], str]
) -> None:
    # H1: too many rows is refused without looking at the rows, even invalid ones.
    client, headers, project = limited

    bad: list[dict[str, Any]] = [{"a": []}] * 4
    response = await upload(client, alice, headers, project, items=bad)

    assert response.json() == {"error": {"code": "invalid_dataset", "reason": "too_many_rows"}}


async def test_body_over_the_limit_is_413_before_parsing(
    alice: World, limited: tuple[AsyncClient, dict[str, str], str]
) -> None:
    client, headers, project = limited
    url = org(alice, "projects", project, "datasets")
    # Not even valid JSON: rejected by size alone, it is never parsed.
    too_big = b"{" + b"x" * 3000

    declared = await client.post(url, content=too_big, headers=headers)

    async def chunks() -> AsyncIterator[bytes]:  # no Content-Length: the bytes read count
        for _ in range(30):
            yield b"x" * 100

    streamed = await client.post(url, content=chunks(), headers=headers)

    for response in (declared, streamed):
        assert response.status_code == 413
        assert response.json() == {"error": {"code": "payload_too_large"}}


async def test_dataset_names_are_unique_per_project_ignoring_case(
    everyone: World, client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    first = await new_project(client, everyone, headers, "P1")
    second = await new_project(client, everyone, headers, "P2")
    assert (await upload(client, everyone, headers, first, name="Set")).status_code == 201

    duplicate = await upload(client, everyone, headers, first, name="SET")
    elsewhere = await upload(client, everyone, headers, second, name="SET")

    assert duplicate.status_code == 409
    assert duplicate.json() == {"error": {"code": "name_taken"}}
    assert elsewhere.status_code == 201


async def test_other_organizations_get_404(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, headers)
    dataset = (await upload(client, everyone, headers, project)).json()
    bob = await sign_in(other_client, "bob@example.com")
    in_b = f"/api/orgs/{everyone.org_b}"

    assert (await upload(other_client, everyone, bob, project)).status_code == 404  # not in A
    b_upload = await other_client.post(
        f"{in_b}/projects/{project}/datasets", json={"name": "x", "items": ITEMS}, headers=bob
    )
    assert b_upload.status_code == 404  # A's project under B's path
    for path in (f"{in_b}/datasets/{dataset['id']}", f"{in_b}/datasets/{dataset['id']}/items"):
        assert (await other_client.get(path)).status_code == 404
    deleted = await other_client.delete(f"{in_b}/datasets/{dataset['id']}", headers=bob)
    assert deleted.status_code == 404
    missing = await client.get(org(everyone, "projects", str(uuid.uuid4()), "datasets"))
    assert missing.status_code == 404


async def test_delete_follows_r13(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    owner = await sign_in(client, "alice@example.com")
    member = await sign_in(other_client, "carol@example.com")
    project = await new_project(client, everyone, owner)
    alices = (await upload(client, everyone, owner, project, name="Alice's")).json()
    carols = (await upload(other_client, everyone, member, project, name="Carol's")).json()

    assert (
        await other_client.delete(org(everyone, "datasets", alices["id"]), headers=member)
    ).status_code == 403
    assert (
        await other_client.delete(org(everyone, "datasets", carols["id"]), headers=member)
    ).status_code == 204
    assert (await client.get(org(everyone, "datasets", carols["id"], "items"))).status_code == 404
    # The owner deletes anyone's.
    assert (
        await client.delete(org(everyone, "datasets", alices["id"]), headers=owner)
    ).status_code == 204


async def test_member_deletes_own_project_only_without_foreign_datasets(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    owner = await sign_in(client, "alice@example.com")
    member = await sign_in(other_client, "carol@example.com")
    project = await new_project(other_client, everyone, member, "Carol's project")
    await upload(other_client, everyone, member, project, name="Mine")
    alices = (await upload(client, everyone, owner, project, name="Alice's")).json()
    target = org(everyone, "projects", project)

    refused = await other_client.delete(target, headers=member)

    assert refused.status_code == 409
    assert refused.json() == {"error": {"code": "project_has_foreign_datasets"}}
    await client.delete(org(everyone, "datasets", alices["id"]), headers=owner)
    assert (await other_client.delete(target, headers=member)).status_code == 204


async def test_admin_or_owner_deletes_a_project_with_anyones_datasets(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    owner = await sign_in(client, "alice@example.com")
    member = await sign_in(other_client, "carol@example.com")
    project = await new_project(other_client, everyone, member, "Carol's project")
    dataset = (await upload(other_client, everyone, member, project)).json()

    assert (
        await client.delete(org(everyone, "projects", project), headers=owner)
    ).status_code == 204
    assert (await client.get(org(everyone, "datasets", dataset["id"]))).status_code == 404


@pytest.fixture
def body_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Records every body read by the upload route (and lets it happen)."""
    calls: list[int] = []
    original = datasets_router.read_body

    async def spy(request: Request, limit: int) -> bytes:
        calls.append(limit)
        return await original(request, limit)

    monkeypatch.setattr(datasets_router, "read_body", spy)
    return calls


async def test_a_non_member_never_gets_the_body_read(
    everyone: World, client: AsyncClient, other_client: AsyncClient, body_reads: list[int]
) -> None:
    # Security review of PR #12, H1 / point 1: session, CSRF, membership, then the body.
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, headers)
    bob = await sign_in(other_client, "bob@example.com")  # not a member of A

    response = await upload(other_client, everyone, bob, project)

    assert response.status_code == 404
    assert body_reads == []
    assert (await upload(client, everyone, headers, project)).status_code == 201
    assert len(body_reads) == 1  # the spy does see a real upload


async def test_uploads_beyond_the_slots_are_refused_before_reading(
    alice: World,
    make_client: Callable[..., Awaitable[AsyncClient]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Security review of PR #12, L3: concurrent uploads per process are bounded.
    client = await make_client(dataset_max_concurrent_uploads=1)
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, alice, headers)
    reading, release = anyio.Event(), anyio.Event()
    reads: list[int] = []
    original = datasets_router.read_body

    async def slow_read(request: Request, limit: int) -> bytes:
        reads.append(limit)
        reading.set()
        await release.wait()
        return await original(request, limit)

    monkeypatch.setattr(datasets_router, "read_body", slow_read)
    first: list[Response] = []
    second: list[Response] = []

    async def run_first() -> None:
        first.append(await upload(client, alice, headers, project, name="First"))

    with anyio.fail_after(20):
        async with anyio.create_task_group() as tg:
            tg.start_soon(run_first)
            await reading.wait()
            second.append(await upload(client, alice, headers, project, name="Second"))
            release.set()

    assert second[0].status_code == 503
    assert second[0].json() == {"error": {"code": "uploads_busy"}}
    assert second[0].headers["Retry-After"] == "5"
    assert len(reads) == 1  # the refused upload was not read
    assert first[0].status_code == 201


async def test_deep_nesting_is_a_422_not_a_500(everyone: World, client: AsyncClient) -> None:
    # Security review of PR #12, M1: json.loads raises RecursionError, not ValueError,
    # and a few KB of brackets gave an unhandled 500.
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, headers)
    deep = b'{"name": "n", "items": ' + b"[" * 100_000 + b"]" * 100_000 + b"}"

    response = await client.post(
        org(everyone, "projects", project, "datasets"),
        content=deep,
        headers={**headers, "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_dataset", "reason": "too_deep"}}


@pytest.mark.parametrize(
    ("items", "outcome"),
    [
        ([{" a ": 1}], ["a"]),  # trimmed
        ([{"e\u0301": 1}], ["\u00e9"]),  # NFC
        ([{"a": 1, "a ": 2}], "duplicate_column"),  # the same column after trimming
        ([{"\u3164": 1}], "invalid_column_name"),
        ([{"a\u2028b": 1}], "invalid_column_name"),
        ([{"   ": 1}], "invalid_column_name"),
    ],
)
async def test_column_names_are_normalized(
    everyone: World, client: AsyncClient, items: list[dict[str, Any]], outcome: Any
) -> None:
    # Security review of PR #12, L2.
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, headers)

    response = await upload(client, everyone, headers, project, items=items)

    if isinstance(outcome, list):
        assert response.status_code == 201, response.text
        assert response.json()["columns"] == outcome
        page = await client.get(org(everyone, "datasets", response.json()["id"], "items"))
        assert list(page.json()["items"][0]) == outcome
    else:
        assert response.json() == {"error": {"code": "invalid_dataset", "reason": outcome}}


async def test_a_dataset_of_unknown_author_counts_as_someone_elses(
    everyone: World,
    client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    # Security review of PR #12, L4: created_by NULL (author gone) must block a member.
    member = await sign_in(client, "carol@example.com")
    project = await new_project(client, everyone, member, "Carol's project")
    dataset = (await upload(client, everyone, member, project)).json()
    async with app_sessions() as s, s.begin():
        await s.execute(
            text("select set_config('app.org_id', :v, true)"), {"v": str(everyone.org_a)}
        )
        await s.execute(
            update(Dataset).where(Dataset.id == uuid.UUID(dataset["id"])).values(created_by=None)
        )

    response = await client.delete(org(everyone, "projects", project), headers=member)

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "project_has_foreign_datasets"}}


async def test_an_admin_deletes_anyones_dataset(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    # Security review of PR #12, L4: the admin branch of R13, not only the owner.
    owner = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, owner)
    alices = (await upload(client, everyone, owner, project)).json()
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")
    admin = await sign_in(other_client, "carol@example.com")

    response = await other_client.delete(org(everyone, "datasets", alices["id"]), headers=admin)

    assert response.status_code == 204


async def test_a_body_that_arrives_too_slowly_is_408(
    alice: World, make_client: Callable[..., Awaitable[AsyncClient]]
) -> None:
    # Second security review of PR #12, M-A: a trickled body held a slot (and the
    # request) with no time limit.
    client = await make_client(dataset_body_timeout=0.5)
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, alice, headers)

    async def trickle() -> AsyncIterator[bytes]:
        yield b'{"name": "slow", "items": ['
        await anyio.sleep(2)
        yield b'{"a": 1}]}'

    with anyio.fail_after(20):
        response = await client.post(
            org(alice, "projects", project, "datasets"), content=trickle(), headers=headers
        )

    assert response.status_code == 408
    assert response.json() == {"error": {"code": "body_timeout"}}


async def test_one_upload_at_a_time_per_user(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    bare_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Second security review of PR #12, M-A: the process slots are shared by every
    # tenant, so one account must not take them all.
    alice = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, alice)
    carol = await sign_in(other_client, "carol@example.com")
    # carol uploads into org B: org A's own limit is not what this test is about.
    b_project = (
        await other_client.post(
            f"/api/orgs/{everyone.org_b}/projects", json={"name": "B"}, headers=carol
        )
    ).json()["id"]
    bare_client.cookies = client.cookies  # a second connection of alice's session
    reading, release = anyio.Event(), anyio.Event()
    original = datasets_router.read_body

    async def first_waits(request: Request, limit: int) -> bytes:
        if not reading.is_set():
            reading.set()
            await release.wait()
        return await original(request, limit)

    monkeypatch.setattr(datasets_router, "read_body", first_waits)
    first: list[Response] = []
    outcomes: dict[str, Response] = {}

    async def run_first() -> None:
        first.append(await upload(client, everyone, alice, project, name="First"))

    with anyio.fail_after(20):
        async with anyio.create_task_group() as tg:
            tg.start_soon(run_first)
            await reading.wait()
            outcomes["alice again"] = await bare_client.post(
                org(everyone, "projects", project, "datasets"),
                json={"name": "Second", "items": ITEMS},
                headers={**alice, "Sec-Fetch-Site": "same-origin"},
            )
            outcomes["carol"] = await other_client.post(
                f"/api/orgs/{everyone.org_b}/projects/{b_project}/datasets",
                json={"name": "Carol's", "items": ITEMS},
                headers=carol,
            )
            release.set()

    assert outcomes["alice again"].status_code == 503
    assert outcomes["alice again"].json() == {"error": {"code": "uploads_busy"}}
    assert outcomes["carol"].status_code == 201
    assert first[0].status_code == 201


async def test_no_pooled_connection_is_held_while_the_body_arrives(
    everyone: World,
    app: FastAPI,
    client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Membership is pre-checked in a short transaction, the body read with no connection,
    # and membership checked again when the write transaction starts.
    headers = await sign_in(client, "carol@example.com")
    project = await new_project(client, everyone, headers)
    pool = (
        cast(async_sessionmaker[AsyncSession], app.state.session_factory)
        .kw["bind"]
        .sync_engine.pool
    )
    held: list[int] = []
    original = datasets_router.read_body

    async def observe(request: Request, limit: int) -> bytes:
        held.append(pool.checkedout())
        return await original(request, limit)

    monkeypatch.setattr(datasets_router, "read_body", observe)

    assert (await upload(client, everyone, headers, project)).status_code == 201
    assert held == [0]


async def test_membership_revoked_while_the_body_arrives_is_404(
    everyone: World,
    client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = await sign_in(client, "carol@example.com")
    project = await new_project(client, everyone, headers)
    original = datasets_router.read_body

    async def carol_removed_meanwhile(request: Request, limit: int) -> bytes:
        async with app_sessions() as s, s.begin():
            await s.execute(
                text("select set_config('app.org_id', :v, true)"), {"v": str(everyone.org_a)}
            )
            await s.execute(delete(Membership).where(Membership.user_id == everyone.carol))
        return await original(request, limit)

    monkeypatch.setattr(datasets_router, "read_body", carol_removed_meanwhile)

    response = await upload(client, everyone, headers, project)

    assert response.status_code == 404


async def _disconnect_mid_body(client: AsyncClient, url: str, headers: dict[str, str]) -> None:
    """Send part of a body straight to the app, then the client goes away."""
    # The app behind the test client, to drive the ASGI protocol by hand.
    application: Any = cast(ASGITransport, vars(client)["_transport"]).app
    cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    raw_headers = [
        (b"cookie", cookie.encode()),
        (b"content-type", b"application/json"),
        (b"content-length", b"1000"),
        (b"sec-fetch-site", b"same-origin"),
        *((k.lower().encode(), v.encode()) for k, v in headers.items()),
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": url,
        "raw_path": url.encode(),
        "query_string": b"",
        "headers": raw_headers,
        "client": ("203.0.113.7", 40000),
        "server": ("test", 80),
    }
    messages = iter(
        [
            {"type": "http.request", "body": b'{"name": "gone", "items": [', "more_body": True},
            {"type": "http.disconnect"},
        ]
    )

    async def receive() -> dict[str, Any]:
        return next(messages, {"type": "http.disconnect"})

    async def send(_message: dict[str, Any]) -> None:
        return None

    with contextlib.suppress(Exception):  # the app may raise on a vanished client
        await application(scope, receive, send)


async def test_the_upload_slot_is_released_after_every_failure(
    alice: World, make_client: Callable[..., Awaitable[AsyncClient]]
) -> None:
    # Second security review of PR #12, L-C: a slot leaked on an error path would block
    # all uploads of the process (one slot here, and one per user).
    client = await make_client(
        dataset_max_concurrent_uploads=1, dataset_max_bytes=2000, dataset_body_timeout=0.5
    )
    headers = await sign_in(client, "alice@example.com")
    project = await new_project(client, alice, headers)
    url = org(alice, "projects", project, "datasets")

    async def slow() -> AsyncIterator[bytes]:
        yield b'{"name": "slow", "items": ['
        await anyio.sleep(2)
        yield b"]}"

    async def failures() -> AsyncIterator[tuple[str, int]]:
        yield "413", (await client.post(url, content=b"x" * 3000, headers=headers)).status_code
        bad: dict[str, Any] = {"name": "n", "items": [{"a": []}]}
        yield "422", (await client.post(url, json=bad, headers=headers)).status_code
        broken = await client.post(
            url, content=b"{not json", headers={**headers, "Content-Type": "application/json"}
        )
        yield "invalid json", broken.status_code
        yield "408", (await client.post(url, content=slow(), headers=headers)).status_code
        await _disconnect_mid_body(client, url, headers)
        yield "disconnect", 0

    expected = {"413": 413, "422": 422, "invalid json": 422, "408": 408, "disconnect": 0}
    with anyio.fail_after(30):
        async for case, status in failures():
            assert status == expected[case], case
            after = await upload(client, alice, headers, project, name=f"after {case}")
            assert after.status_code == 201, f"slot not released after {case}: {after.text}"


def test_the_upload_route_declares_no_body_parameter() -> None:
    # Second security review of PR #12, L-D: a pydantic body parameter would make FastAPI
    # read and parse the body BEFORE the dependencies (session, membership, slot), and
    # the read_body spy in the tests above would not notice.
    (route,) = [
        ctx.original_route
        for ctx in iter_route_contexts(create_app(Settings(environment="dev")).routes)
        if isinstance(ctx.original_route, APIRoute) and ctx.name == "upload_dataset"
    ]
    assert route.dependant.body_params == []


async def test_one_organization_cannot_take_every_upload_slot(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    bare_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Third security review of PR #12, M1: an admin could invite extra accounts and use
    # them to hold both process slots. With 2 slots an organization gets max(1, 2 - 1) = 1.
    alice = await sign_in(client, "alice@example.com")
    project = await new_project(client, everyone, alice)
    carol = await sign_in(other_client, "carol@example.com")  # also in org A
    bare_client.headers["Sec-Fetch-Site"] = "same-origin"
    bob = await sign_in(bare_client, "bob@example.com")  # org B
    b_project = (
        await bare_client.post(
            f"/api/orgs/{everyone.org_b}/projects",
            json={"name": "B"},
            headers={**bob, "Sec-Fetch-Site": "same-origin"},
        )
    ).json()["id"]
    reading, release = anyio.Event(), anyio.Event()
    original = datasets_router.read_body

    async def first_waits(request: Request, limit: int) -> bytes:
        if not reading.is_set():
            reading.set()
            await release.wait()
        return await original(request, limit)

    monkeypatch.setattr(datasets_router, "read_body", first_waits)
    first: list[Response] = []
    outcomes: dict[str, Response] = {}

    async def run_first() -> None:
        first.append(await upload(client, everyone, alice, project, name="Alice's"))

    with anyio.fail_after(20):
        async with anyio.create_task_group() as tg:
            tg.start_soon(run_first)
            await reading.wait()
            outcomes["carol, same org"] = await upload(
                other_client, everyone, carol, project, name="Carol's"
            )
            outcomes["bob, other org"] = await bare_client.post(
                f"/api/orgs/{everyone.org_b}/projects/{b_project}/datasets",
                json={"name": "Bob's", "items": ITEMS},
                headers={**bob, "Sec-Fetch-Site": "same-origin"},
            )
            release.set()

    assert outcomes["carol, same org"].status_code == 503
    assert outcomes["carol, same org"].json() == {"error": {"code": "uploads_busy"}}
    assert outcomes["bob, other org"].status_code == 201
    assert first[0].status_code == 201


@pytest.mark.parametrize(("slots", "per_org"), [(1, 1), (2, 1), (3, 2), (5, 4)])
def test_per_organization_upload_limit_defaults_to_max_1_slots_minus_1(
    slots: int, per_org: int
) -> None:
    settings = Settings(environment="dev", dataset_max_concurrent_uploads=slots)
    assert settings.dataset_uploads_per_org == per_org
    explicit = Settings(
        environment="dev",
        dataset_max_concurrent_uploads=5,
        dataset_max_concurrent_uploads_per_org=3,
    )
    assert explicit.dataset_uploads_per_org == 3


async def test_the_process_slots_bound_uploads_across_organizations(
    everyone: World,
    make_client: Callable[..., Awaitable[AsyncClient]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Fourth security review of PR #12, L2: the process-wide bound is the memory limit of
    # ADR-0005, and no test failed without it (per-user and per-org limits fired first).
    alice_client = await make_client(dataset_max_concurrent_uploads=1)
    transport = cast(ASGITransport, vars(alice_client)["_transport"])  # the same app
    async with AsyncClient(
        transport=transport, base_url="http://test", headers={"Sec-Fetch-Site": "same-origin"}
    ) as bob_client:
        alice = await sign_in(alice_client, "alice@example.com")
        project = await new_project(alice_client, everyone, alice)
        bob = await sign_in(bob_client, "bob@example.com")  # org B: other user, other org
        b_project = (
            await bob_client.post(
                f"/api/orgs/{everyone.org_b}/projects", json={"name": "B"}, headers=bob
            )
        ).json()["id"]
        reading, release = anyio.Event(), anyio.Event()
        reads: list[int] = []
        original = datasets_router.read_body

        async def first_waits(request: Request, limit: int) -> bytes:
            reads.append(limit)
            if not reading.is_set():
                reading.set()
                await release.wait()
            return await original(request, limit)

        monkeypatch.setattr(datasets_router, "read_body", first_waits)
        first: list[Response] = []
        second: list[Response] = []

        async def run_first() -> None:
            first.append(await upload(alice_client, everyone, alice, project, name="A"))

        with anyio.fail_after(20):
            async with anyio.create_task_group() as tg:
                tg.start_soon(run_first)
                await reading.wait()
                second.append(
                    await bob_client.post(
                        f"/api/orgs/{everyone.org_b}/projects/{b_project}/datasets",
                        json={"name": "B", "items": ITEMS},
                        headers=bob,
                    )
                )
                release.set()

    assert second[0].status_code == 503
    assert second[0].json() == {"error": {"code": "uploads_busy"}}
    assert len(reads) == 1  # bob's body was never read
    assert first[0].status_code == 201


@pytest.mark.parametrize(("slots", "per_org"), [(2, 2), (2, 5), (3, 3)])
def test_a_per_org_limit_that_would_let_one_tenant_take_every_slot_is_refused(
    slots: int, per_org: int
) -> None:
    # Fourth security review of PR #12, L3: such a setting silently reopens the M1 hole.
    with pytest.raises(ValueError, match="per_org"):
        Settings(
            environment="dev",
            dataset_max_concurrent_uploads=slots,
            dataset_max_concurrent_uploads_per_org=per_org,
        )
    # A single slot cannot be shared anyway; one per organization is the only choice.
    assert (
        Settings(environment="dev", dataset_max_concurrent_uploads=1).dataset_uploads_per_org == 1
    )
