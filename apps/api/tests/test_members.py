"""Members: list, role change, removal, leaving (ADR-0004, "Защита последнего owner").

World in org A: alice owner, carol member; bob is added per test where needed.
"""

import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.models import UserSession

from world import World, add_member, invitations_url, invite, legacy_invitation, set_role, sign_in

pytestmark = pytest.mark.anyio

Sessions = async_sessionmaker[AsyncSession]


def members(world: World, user_id: uuid.UUID | None = None) -> str:
    base = f"/api/orgs/{world.org_a}/members"
    return f"{base}/{user_id}" if user_id else base


async def patch(
    client: AsyncClient, world: World, headers: dict[str, str], user_id: uuid.UUID, role: str
) -> Response:
    return await client.patch(members(world, user_id), json={"role": role}, headers=headers)


async def roles_in_a(client: AsyncClient, world: World) -> dict[str, str]:
    return {m["email"]: m["role"] for m in (await client.get(members(world))).json()}


async def test_members_see_the_member_list_and_outsiders_get_404(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    await sign_in(client, "carol@example.com")
    await sign_in(other_client, "bob@example.com")

    listed = (await client.get(members(everyone))).json()

    assert [(m["email"], m["role"]) for m in listed] == [
        ("alice@example.com", "owner"),
        ("carol@example.com", "member"),
    ]
    assert listed[0]["user_id"] == str(everyone.alice)
    assert (await other_client.get(members(everyone))).status_code == 404


async def test_owner_can_grant_any_role(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")

    assert (await patch(client, everyone, headers, everyone.carol, "admin")).status_code == 204
    assert (await patch(client, everyone, headers, everyone.carol, "owner")).status_code == 204
    assert (await roles_in_a(client, everyone))["carol@example.com"] == "owner"


async def test_admin_manages_members_and_admins_but_not_owners(
    everyone: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")
    await add_member(app_sessions, everyone.org_a, everyone.bob, "member")
    headers = await sign_in(client, "carol@example.com")

    assert (await patch(client, everyone, headers, everyone.bob, "admin")).status_code == 204
    assert (await patch(client, everyone, headers, everyone.bob, "member")).status_code == 204
    assert (await patch(client, everyone, headers, everyone.bob, "owner")).status_code == 403
    assert (await patch(client, everyone, headers, everyone.alice, "admin")).status_code == 403
    remove_owner = await client.delete(members(everyone, everyone.alice), headers=headers)
    assert remove_owner.status_code == 403
    remove_bob = await client.delete(members(everyone, everyone.bob), headers=headers)
    assert remove_bob.status_code == 204
    assert await roles_in_a(client, everyone) == {
        "alice@example.com": "owner",
        "carol@example.com": "admin",
    }


async def test_an_admin_removes_another_admin(
    everyone: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    """ADR-0004 (rights, revision of 2026-11-10): an admin changes and removes members and
    admins. The web UI offers this (features/members/permissions.ts); nothing here tested it
    before."""
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")
    await add_member(app_sessions, everyone.org_a, everyone.bob, "admin")
    headers = await sign_in(client, "carol@example.com")

    removed = await client.delete(members(everyone, everyone.bob), headers=headers)

    assert removed.status_code == 204
    assert await roles_in_a(client, everyone) == {
        "alice@example.com": "owner",
        "carol@example.com": "admin",
    }


async def test_members_cannot_change_anyone(
    everyone: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    await add_member(app_sessions, everyone.org_a, everyone.bob, "member")
    headers = await sign_in(client, "carol@example.com")

    assert (await patch(client, everyone, headers, everyone.bob, "admin")).status_code == 403
    assert (
        await client.delete(members(everyone, everyone.bob), headers=headers)
    ).status_code == 403


async def test_nobody_changes_or_removes_themselves_here(
    everyone: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    await add_member(app_sessions, everyone.org_a, everyone.bob, "owner")  # not the last owner
    headers = await sign_in(client, "alice@example.com")

    assert (await patch(client, everyone, headers, everyone.alice, "member")).status_code == 403
    remove_self = await client.delete(members(everyone, everyone.alice), headers=headers)
    assert remove_self.status_code == 403


async def test_unknown_and_foreign_users_are_404(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")

    assert (await patch(client, everyone, headers, uuid.uuid4(), "member")).status_code == 404
    # bob exists, but is not a member of A.
    assert (await patch(client, everyone, headers, everyone.bob, "member")).status_code == 404
    assert (
        await client.delete(members(everyone, everyone.bob), headers=headers)
    ).status_code == 404


async def test_role_change_and_removal_need_recent_authentication(
    everyone: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    headers = await sign_in(client, "alice@example.com")
    async with app_sessions() as s, s.begin():
        await s.execute(
            update(UserSession).values(reauthenticated_at=func.now() - timedelta(minutes=16))
        )

    changed = await patch(client, everyone, headers, everyone.carol, "admin")
    removed = await client.delete(members(everyone, everyone.carol), headers=headers)

    for response in (changed, removed):
        assert response.status_code == 403
        assert response.json() == {"error": {"code": "reauthentication_required"}}
    assert (await roles_in_a(client, everyone))["carol@example.com"] == "member"


async def test_leave(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "carol@example.com")

    assert (
        await client.post(f"/api/orgs/{everyone.org_a}/leave", headers=headers)
    ).status_code == 204
    assert (await client.get(f"/api/orgs/{everyone.org_a}")).status_code == 404
    assert [o["name"] for o in (await client.get("/api/orgs")).json()] == ["B"]


async def test_the_last_owner_cannot_leave_but_one_of_two_can(
    everyone: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    headers = await sign_in(client, "alice@example.com")
    leave = f"/api/orgs/{everyone.org_a}/leave"

    response = await client.post(leave, headers=headers)

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "last_owner"}}
    await add_member(app_sessions, everyone.org_a, everyone.bob, "owner")
    assert (await client.post(leave, headers=headers)).status_code == 204


async def test_an_owner_can_demote_or_remove_another_owner(
    everyone: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    await add_member(app_sessions, everyone.org_a, everyone.bob, "owner")
    headers = await sign_in(client, "alice@example.com")

    assert (await patch(client, everyone, headers, everyone.bob, "admin")).status_code == 204
    await set_role(app_sessions, everyone.org_a, everyone.bob, "owner")
    assert (
        await client.delete(members(everyone, everyone.bob), headers=headers)
    ).status_code == 204
    assert await roles_in_a(client, everyone) == {
        "alice@example.com": "owner",
        "carol@example.com": "member",
    }


async def _invitation_statuses(client: AsyncClient, world: World) -> dict[str, str]:
    listed = (await client.get(invitations_url(world.org_a))).json()
    return {i["email"]: i["status"] for i in listed}


@pytest.mark.parametrize("change", ["demote", "remove", "leave"])
async def test_invitations_do_not_outlive_the_inviters_right(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: Sessions,
    change: str,
) -> None:
    # Security review of PR #11, M3: a removed admin must not come back through a link.
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")
    carol = await sign_in(other_client, "carol@example.com")
    # An admin invitation from before member-only invitations.
    await legacy_invitation(
        app_sessions, everyone.org_a, "alt-admin@example.com", "admin", everyone.carol
    )
    await invite(other_client, everyone, carol, "plain@example.com")
    alice = await sign_in(client, "alice@example.com")

    if change == "demote":
        assert (await patch(client, everyone, alice, everyone.carol, "member")).status_code == 204
        expected = {"alt-admin@example.com": "revoked", "plain@example.com": "pending"}
    elif change == "remove":
        removed = await client.delete(members(everyone, everyone.carol), headers=alice)
        assert removed.status_code == 204
        expected = {"alt-admin@example.com": "revoked", "plain@example.com": "revoked"}
    else:
        left = await other_client.post(f"/api/orgs/{everyone.org_a}/leave", headers=carol)
        assert left.status_code == 204
        expected = {"alt-admin@example.com": "revoked", "plain@example.com": "revoked"}

    assert await _invitation_statuses(client, everyone) == expected
