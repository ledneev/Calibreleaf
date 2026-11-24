"""Prompts API: members create a prompt with its first version (ADR-0008 section 2).

World in org A: alice owner, carol member. bob is the owner of B only.
"""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from benchpress_api.main import create_app
from benchpress_api.run_settings import RunSettings
from benchpress_api.settings import Settings

from world import World, sign_in

pytestmark = pytest.mark.anyio

TWO_BYTE = chr(0x451)  # a letter of two UTF-8 bytes


async def _project(client: AsyncClient, world: World, headers: dict[str, str]) -> str:
    response = await client.post(
        f"/api/orgs/{world.org_a}/projects", json={"name": "P"}, headers=headers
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
