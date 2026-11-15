"""Projects API: members read and create; the author or an admin/owner edits and deletes.

World in org A: alice owner, carol member. bob is the owner of B only.
"""

import uuid
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from world import World, set_role, sign_in

pytestmark = pytest.mark.anyio


def projects_url(world: World, *rest: str) -> str:
    return "/".join([f"/api/orgs/{world.org_a}/projects", *rest])


async def create(
    client: AsyncClient, world: World, headers: dict[str, str], name: str, **extra: Any
) -> Response:
    return await client.post(projects_url(world), json={"name": name, **extra}, headers=headers)


async def test_create_list_get(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "carol@example.com")  # a member creates

    response = await create(
        client, everyone, headers, "  Support bot ", description="Line 1\nLine 2"
    )

    assert response.status_code == 201
    project = response.json()
    assert (project["name"], project["description"]) == ("Support bot", "Line 1\nLine 2")
    assert project["created_by"] == str(everyone.carol)
    assert [p["id"] for p in (await client.get(projects_url(everyone))).json()] == [project["id"]]
    assert (await client.get(projects_url(everyone, project["id"]))).json() == project


async def test_names_are_unique_per_organization_ignoring_case(
    everyone: World, client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    first = (await create(client, everyone, headers, "Alpha")).json()
    other = (await create(client, everyone, headers, "Beta")).json()

    duplicate = await create(client, everyone, headers, "ALPHA")
    rename = await client.patch(
        projects_url(everyone, other["id"]), json={"name": "alpha"}, headers=headers
    )

    for response in (duplicate, rename):
        assert response.status_code == 409
        assert response.json() == {"error": {"code": "name_taken"}}
    assert first["name"] == "Alpha"


@pytest.mark.parametrize(
    "body",
    [{"name": ""}, {"name": "a\nb"}, {"name": "x" * 201}, {"name": "ok", "description": "\u202e"}],
)
async def test_invalid_input_is_rejected(
    everyone: World, client: AsyncClient, body: dict[str, str]
) -> None:
    headers = await sign_in(client, "alice@example.com")
    response = await client.post(projects_url(everyone), json=body, headers=headers)
    assert response.status_code == 422


async def test_author_edits_and_deletes_own_project(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "carol@example.com")
    project = (await create(client, everyone, headers, "Mine")).json()
    target = projects_url(everyone, project["id"])

    patched = await client.patch(target, json={"description": "updated"}, headers=headers)

    assert patched.status_code == 200
    assert (patched.json()["name"], patched.json()["description"]) == ("Mine", "updated")
    assert (await client.delete(target, headers=headers)).status_code == 204
    assert (await client.get(target)).status_code == 404


async def test_member_cannot_edit_or_delete_someone_elses_project(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    owner = await sign_in(client, "alice@example.com")
    project = (await create(client, everyone, owner, "Alice's")).json()
    member = await sign_in(other_client, "carol@example.com")
    target = projects_url(everyone, project["id"])

    patched = await other_client.patch(target, json={"name": "mine now"}, headers=member)
    deleted = await other_client.delete(target, headers=member)

    assert (patched.status_code, deleted.status_code) == (403, 403)
    assert (await client.get(target)).json()["name"] == "Alice's"


@pytest.mark.parametrize("role", ["admin", "owner"])
async def test_admins_and_owners_manage_any_project(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
    role: str,
) -> None:
    member = await sign_in(client, "carol@example.com")
    project = (await create(client, everyone, member, "Carol's")).json()
    target = projects_url(everyone, project["id"])
    if role == "admin":
        # Directly in the database: this test is about projects, not the last-owner rule.
        await set_role(app_sessions, everyone.org_a, everyone.alice, "admin")
    manager = await sign_in(other_client, "alice@example.com")

    assert (
        await other_client.patch(target, json={"name": "Renamed"}, headers=manager)
    ).status_code == 200
    assert (await other_client.delete(target, headers=manager)).status_code == 204


async def test_other_organizations_get_404(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    project = (await create(client, everyone, headers, "Secret")).json()
    bob = await sign_in(other_client, "bob@example.com")
    in_b = f"/api/orgs/{everyone.org_b}/projects/{project['id']}"

    # Not a member of A at all, and A's project id under B's path: both 404.
    assert (await other_client.get(projects_url(everyone))).status_code == 404
    assert (await other_client.get(in_b)).status_code == 404
    assert (await other_client.patch(in_b, json={"name": "x"}, headers=bob)).status_code == 404
    assert (await other_client.delete(in_b, headers=bob)).status_code == 404
    assert (await client.get(projects_url(everyone, str(uuid.uuid4())))).status_code == 404


@pytest.mark.parametrize(
    "name",
    ["Line\u2028break", "Para\u2029graph", "\u3164", "Blank\u2800", "\u3164Alpha"],
)
async def test_names_reject_invisible_separators_and_blanks(
    everyone: World, client: AsyncClient, name: str
) -> None:
    # Security review of PR #12, L2: Zl/Zp and characters that render blank.
    headers = await sign_in(client, "alice@example.com")
    assert (await create(client, everyone, headers, name)).status_code == 422


async def test_description_rejects_unicode_separators(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")
    response = await create(client, everyone, headers, "Ok", description="a\u2029b")
    assert response.status_code == 422


async def test_names_are_nfc_normalized_so_forms_cannot_duplicate(
    everyone: World, client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    decomposed = "Cafe\u0301"  # NFD of "Caf\u00e9"

    first = await create(client, everyone, headers, decomposed)
    duplicate = await create(client, everyone, headers, "Caf\u00e9")

    assert first.json()["name"] == "Caf\u00e9"
    assert duplicate.status_code == 409
