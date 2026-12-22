"""Prompts API: members create a prompt with its first version (ADR-0008 section 2).

World in org A: alice owner, carol member. bob is the owner of B only.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from time import perf_counter
from typing import Any, cast

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.main import create_app
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import prompts
from benchpress_api.services.prompt_template import has_literal_open_braces
from benchpress_api.settings import Settings

from world import SET_ORG, World, set_role, sign_in

pytestmark = pytest.mark.anyio

TWO_BYTE = chr(0x451)  # a letter of two UTF-8 bytes


async def _project(client: AsyncClient, world: World, headers: dict[str, str]) -> str:
    response = await client.post(
        f"/api/orgs/{world.org_a}/projects", json={"name": str(uuid.uuid4())}, headers=headers
    )
    assert response.status_code == 201
    return response.json()["id"]


def _url(world: World, project_id: str) -> str:
    return f"/api/orgs/{world.org_a}/projects/{project_id}/prompts"


async def test_a_member_creates_a_prompt_with_its_first_version(
    everyone: World, client: AsyncClient
) -> None:
    owner = await sign_in(client, "alice@example.com")
    project_id = await _project(client, everyone, owner)
    member = await sign_in(client, "carol@example.com")

    response = await client.post(
        _url(everyone, project_id),
        json={"name": " Support ", "system": "  Be brief.\n", "user_template": "Q: {{q}} {{q}}"},
        headers=member,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["name"], body["project_id"], body["created_by"]) == (
        "Support",
        project_id,
        str(everyone.carol),
    )
    version = body["version"]
    # The texts are kept as sent: whitespace in a prompt is content.
    assert (version["version"], version["system"], version["user_template"]) == (
        1,
        "  Be brief.\n",
        "Q: {{q}} {{q}}",
    )
    assert version["variables"] == ["q"]


async def test_another_organizations_project_is_not_found(
    everyone: World, client: AsyncClient
) -> None:
    alice = await sign_in(client, "alice@example.com")
    project_id = await _project(client, everyone, alice)
    bob = await sign_in(client, "bob@example.com")

    as_outsider = await client.post(
        _url(everyone, project_id), json={"name": "x", "user_template": "q"}, headers=bob
    )
    # bob's own organization, with org A's project id.
    in_own_org = await client.post(
        f"/api/orgs/{everyone.org_b}/projects/{project_id}/prompts",
        json={"name": "x", "user_template": "q"},
        headers=bob,
    )

    assert as_outsider.status_code == 404
    assert in_own_org.status_code == 404
    assert in_own_org.json() == {"error": {"code": "not_found"}}


async def test_csrf_is_required(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")
    project_id = await _project(client, everyone, headers)

    response = await client.post(
        _url(everyone, project_id), json={"name": "x", "user_template": "q"}
    )

    assert response.status_code == 403
    assert response.json() == {"error": {"code": "csrf_invalid"}}


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ({"user_template": "  \n "}, "empty_template"),
        ({"user_template": "a" + chr(0) + "b"}, "invalid_unicode"),
        ({"user_template": "q", "system": chr(0)}, "invalid_unicode"),
    ],
)
async def test_texts_postgres_cannot_store_or_an_empty_template_are_refused(
    everyone: World, client: AsyncClient, body: dict[str, Any], reason: str
) -> None:
    headers = await sign_in(client, "alice@example.com")
    project_id = await _project(client, everyone, headers)

    response = await client.post(
        _url(everyone, project_id), json={"name": "x", **body}, headers=headers
    )

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_prompt", "reason": reason}}


async def test_a_lone_surrogate_is_refused_not_a_server_error(
    everyone: World, client: AsyncClient
) -> None:
    """A lone surrogate is valid JSON escaping but not UTF-8 (ADR-0005's 500 lesson)."""
    headers = await sign_in(client, "alice@example.com")
    project_id = await _project(client, everyone, headers)
    escape = chr(92) + "ud800"  # the six characters of the JSON escape, built by code

    response = await client.post(
        _url(everyone, project_id),
        content='{"name": "x", "user_template": "a' + escape + 'b"}',
        headers={**headers, "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_prompt", "reason": "invalid_unicode"}}


@pytest.fixture
async def small_limit_client(everyone: World, settings: Settings) -> AsyncIterator[AsyncClient]:
    application = create_app(settings, RunSettings(prompt_text_max_bytes=8))
    async with application.router.lifespan_context(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(
            transport=transport, base_url="http://test", headers={"Sec-Fetch-Site": "same-origin"}
        ) as http:
            yield http


@pytest.mark.parametrize("field", ["system", "user_template"])
async def test_each_text_is_limited_in_utf8_bytes_as_sent(
    everyone: World, small_limit_client: AsyncClient, field: str
) -> None:
    client = small_limit_client
    headers = await sign_in(client, "alice@example.com")
    project_id = await _project(client, everyone, headers)
    base = {"name": "x", "user_template": "q"}

    # Four two-byte letters are eight bytes: at the limit. Surrounding spaces count.
    at_limit = await client.post(
        _url(everyone, project_id), json={**base, field: TWO_BYTE * 4}, headers=headers
    )
    over = await client.post(
        _url(everyone, project_id), json={**base, field: " " + TWO_BYTE * 4}, headers=headers
    )

    assert at_limit.status_code == 201, at_limit.text
    assert over.status_code == 422
    assert over.json() == {"error": {"code": "invalid_prompt", "reason": "too_large"}}


async def test_version_race_and_project_scope(everyone: World, client: AsyncClient) -> None:
    author = await sign_in(client, "carol@example.com")
    project_id = await _project(client, everyone, author)
    base = _url(everyone, project_id)
    first = (
        await client.post(base, json={"name": "Test", "user_template": "v1 {{a}}"}, headers=author)
    ).json()
    path = "/" + first["id"] + "/versions"
    data = {
        "expected_version": 1,
        "system": "  private  ",
        "user_template": "v2 {{q}} {{q}} {{unused-field}}",
    }
    results = await asyncio.gather(
        *[client.post(base + path, json=data, headers=author) for _ in range(2)]
    )
    assert sorted(r.status_code for r in results) == [201, 409]
    second = next(r.json() for r in results if r.status_code == 201)
    listing = base.removesuffix("/prompts") + "/prompt-versions"
    for index, record in enumerate([second, first]):
        page = await client.get(listing, params={"limit": 1, "offset": index})
        assert "private" not in page.text and "user_template" not in page.text
        assert "unused-field" not in page.text and "system" not in page.text
        assert page.json()["has_more"] == (index == 0)
        (item,) = page.json()["items"]
        assert item["has_literal_open_braces"] is (index == 0)
        assert item["can_append"] and item["latest_version"] == 2
        assert item["version"] == 2 - index and item["variables"] == record["version"]["variables"]
        opened = await client.get(listing + "/" + item["id"])
        assert "no-store" in opened.headers["cache-control"] and opened.json() == record
    assert second["version"]["system"] == data["system"]
    assert second["version"]["variables"] == ["q"]
    assert first["version"]["id"] != second["version"]["id"]
    other = await _project(client, everyone, author)
    assert not (await client.get(listing.replace(project_id, other))).json()["items"]
    wrong = base.replace(project_id, other)
    assert (await client.post(wrong + path, json=data, headers=author)).status_code == 404
    assert (
        await client.get(listing.replace(project_id, other) + "/" + first["version"]["id"])
    ).status_code == 404
    assert (await client.delete(base.removesuffix("/prompts"), headers=author)).status_code == 204


async def test_list_reads_one_page_of_user_templates_in_one_query(
    everyone: World,
    client: AsyncClient,
    app: FastAPI,
    app_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = await sign_in(client, "carol@example.com")
    project = await _project(client, everyone, headers)
    base = _url(everyone, project)
    first = await client.post(
        base, headers=headers, json={"name": "Page", "user_template": "constant"}
    )
    assert first.status_code == 201
    cap = RunSettings().prompt_text_max_bytes
    async with app_sessions() as db, db.begin():
        await db.execute(SET_ORG, {"v": str(everyone.org_a)})
        # Include both an offset and a lookahead. Neither should bring back any text.
        await db.execute(
            text("""
                INSERT INTO prompt_versions
                    (id, org_id, prompt_id, version, system, user_template, variables, created_at)
                SELECT gen_random_uuid(), :org, :prompt, n, '{{private system}}',
                       repeat('x', :cap - 2) || CASE WHEN n % 2 = 0 THEN '{{' ELSE '}}' END,
                       '{}', now() + n * interval '1 second'
                FROM generate_series(2, 112) AS t(n)
            """),
            {"org": everyone.org_a, "prompt": uuid.UUID(first.json()["id"]), "cap": cap},
        )

    sizes: list[int] = []
    queries = 0

    def measure(template: str) -> bool:
        sizes.append(len(template.encode()))
        return has_literal_open_braces(template)

    def count(_: Any, _cursor: Any, sql: str, _params: Any, _ctx: Any, _multi: bool) -> None:
        nonlocal queries
        if "prompt_versions" in sql.lower():
            queries += 1

    monkeypatch.setattr(prompts, "has_literal_open_braces", measure)
    factory = cast(async_sessionmaker[AsyncSession], app.state.session_factory)
    engine = factory.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        started = perf_counter()
        response = await client.get(
            base.removesuffix("/prompts") + "/prompt-versions", params={"limit": 100, "offset": 5}
        )
        elapsed = perf_counter() - started
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response.status_code == 200
    assert queries == 1
    assert sizes == [cap] * 100
    assert "private" not in response.text and "xxx" not in response.text
    data = response.json()
    assert data["has_more"]
    assert [r["version"] for r in data["items"]] == list(range(107, 7, -1))
    for row in data["items"]:
        assert row["latest_version"] == 112
        assert row["has_literal_open_braces"] is (row["version"] % 2 == 0)
    print(
        f"page_inputs queries={queries} templates={len(sizes)} bytes={sum(sizes)} "
        f"response_bytes={len(response.content)} request_ms={elapsed * 1000:.1f}"
    )


async def test_append_rights_and_project_cascade(
    everyone: World, client: AsyncClient, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    author = await sign_in(client, "carol@example.com")
    project_id = await _project(client, everyone, author)
    base = _url(everyone, project_id)
    project = base.removesuffix("/prompts")
    first = (
        await client.post(base, json={"name": "Test", "user_template": "one"}, headers=author)
    ).json()
    append = base + "/" + first["id"] + "/versions"
    versions = project + "/prompt-versions"
    read = versions + "/" + first["version"]["id"]
    data = {"expected_version": 1, "user_template": "two"}
    outsider = await sign_in(client, "bob@example.com")
    assert (await client.get(read)).status_code == (await client.get(versions)).status_code == 404
    assert (await client.post(append, headers=outsider, json=data)).status_code == 404
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(everyone.org_a)})
        await s.execute(
            text("INSERT INTO memberships(org_id,user_id,role) VALUES(:org,:user,'member')"),
            {"org": everyone.org_a, "user": everyone.bob},
        )
    assert not (await client.get(versions)).json()["items"][0]["can_append"]
    assert (await client.get(read)).json() == first
    assert (await client.post(append, headers=outsider, json=data)).status_code == 403
    copy = await client.post(base, headers=outsider, json={"name": "Copy", "user_template": "one"})
    assert copy.status_code == 201 and copy.json()["created_by"] == str(everyone.bob)
    await set_role(app_sessions, everyone.org_a, everyone.bob, "admin")
    assert (await client.get(versions)).json()["items"][1]["can_append"]
    assert (await client.post(append, headers=outsider, json=data)).status_code == 201
    owner = await sign_in(client, "alice@example.com")
    assert (
        await client.post(append, headers=owner, json={**data, "expected_version": 2})
    ).status_code == 201
    assert (await client.delete(project, headers=owner)).status_code == 204

    # A member owns every project resource except a version added by an admin.
    author = await sign_in(client, "carol@example.com")
    project_id = await _project(client, everyone, author)
    base = _url(everyone, project_id)
    first = (
        await client.post(base, headers=author, json={"name": "X", "user_template": "one"})
    ).json()
    owner = await sign_in(client, "alice@example.com")
    result = await client.post(base + "/" + first["id"] + "/versions", headers=owner, json=data)
    assert result.status_code == 201
    author = await sign_in(client, "carol@example.com")
    denied = await client.delete(base.removesuffix("/prompts"), headers=author)
    assert (
        denied.status_code == 409 and denied.json()["error"]["code"] == "project_has_foreign_runs"
    )


async def test_body_not_read_on_session_csrf_or_membership_denial(
    everyone: World, client: AsyncClient
) -> None:
    base = _url(everyone, str(uuid.uuid4())).removesuffix("/prompts")
    paths = [
        "/prompts",
        f"/prompts/{uuid.uuid4()}/versions",
        "/experiments",
        "/experiments/estimate",
    ]
    reads = 0

    async def stream() -> AsyncIterator[bytes]:
        nonlocal reads
        reads += 1
        yield b'{"a":"sensitive","a":"secret"}'

    async def send(expected: int, headers: dict[str, str]) -> None:
        for path in paths:
            response = await client.post(
                base + path,
                content=stream(),
                headers={**headers, "Content-Type": "application/json"},
            )
            assert response.status_code == expected and "secret" not in response.text

    await send(401, {})
    await sign_in(client, "carol@example.com")
    await send(403, {})
    outsider = await sign_in(client, "bob@example.com")
    await send(404, outsider)
    assert reads == 0
    member = await sign_in(client, "carol@example.com")
    await send(422, member)
    assert reads == 4


async def test_json_wire_limit_and_maximal_escaped_prompt(
    everyone: World, client: AsyncClient
) -> None:
    headers = await sign_in(client, "carol@example.com")
    base = _url(everyone, await _project(client, everyone, headers))
    headers["Content-Type"] = "application/json"
    escaped = (chr(92) + "u0071") * 65_536
    payload = '{"name":"Escaped","system":"' + escaped + '","user_template":"' + escaped + '"}'
    result = await client.post(base, content=payload, headers=headers)
    assert result.status_code == 201 and result.json()["version"]["system"] == "q" * 65536
    for target, limit in [
        (base, 12 * 65_536 + 8192),
        (base.removesuffix("/prompts") + "/experiments", 65_536),
    ]:

        async def oversized(size: int = limit) -> AsyncIterator[bytes]:
            yield b" " * size
            yield b"x"

        denied = await client.post(
            target, content=oversized(), headers={**headers, "Content-Length": "1"}
        )
        assert denied.status_code == 413


@pytest.mark.parametrize("unknown_prompt", [False, True])
async def test_unattributed_version_is_not_owned_by_a_member(
    everyone: World,
    client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
    unknown_prompt: bool,
) -> None:
    member = await sign_in(client, "carol@example.com")
    project = await _project(client, everyone, member)
    base = _url(everyone, project)
    prompt = uuid.uuid4()
    async with app_sessions() as db, db.begin():
        await db.execute(SET_ORG, {"v": str(everyone.org_a)})
        await db.execute(
            text("""INSERT INTO prompts(id,org_id,project_id,name,created_by,created_at)
                VALUES(:id,:org,:project,'Example',:author,now())"""),
            {
                "id": prompt,
                "org": everyone.org_a,
                "project": uuid.UUID(project),
                "author": None if unknown_prompt else everyone.carol,
            },
        )
        await db.execute(
            text("""INSERT INTO prompt_versions(org_id,prompt_id,version,system,user_template,
                variables,created_by,created_at)
                VALUES(:org,:id,1,'','anonymous','{}',NULL,now())"""),
            {"org": everyone.org_a, "id": prompt},
        )
    project_url = base.removesuffix("/prompts")
    (item,) = (await client.get(project_url + "/prompt-versions")).json()["items"]
    assert item["can_append"] == (not unknown_prompt)
    refused = await client.delete(project_url, headers=member)
    assert (
        refused.status_code == 409 and refused.json()["error"]["code"] == "project_has_foreign_runs"
    )
    path = f"{base}/{prompt}/versions"
    body = {"user_template": "new", "expected_version": 1}
    if unknown_prompt:
        assert (await client.post(path, headers=member, json=body)).status_code == 403
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")
    assert (await client.post(path, headers=member, json=body)).status_code == 201
    assert (await client.delete(project_url, headers=member)).status_code == 204
