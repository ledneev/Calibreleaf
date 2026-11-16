"""Creating, listing and revoking invitations (ADR-0004, "Регистрация: только по приглашениям")."""

import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.models import Invitation, UserSession
from benchpress_api.services.sessions import hash_token

from world import World, invitations_url, invite, set_role, sign_in, token_of

pytestmark = pytest.mark.anyio


def url(world: World, *rest: str) -> str:
    return "/".join([invitations_url(world.org_a), *rest])


async def test_owner_invites_and_the_link_carries_the_only_copy_of_the_token(
    everyone: World, client: AsyncClient, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    headers = await sign_in(client, "alice@example.com")

    body = await invite(client, everyone, headers, " New@Example.COM ", "admin")

    invitation = body["invitation"]
    assert invitation["email"] == "new@example.com"
    assert (invitation["role"], invitation["status"]) == ("admin", "pending")
    assert invitation["invited_by"] == str(everyone.alice)
    assert body["link"].startswith("http://localhost:5173/invite#token=")
    token = token_of(body["link"])
    assert len(token) >= 43  # token_urlsafe(32)
    # Only the hash is stored, and it is the hash of the token in the link.
    async with app_sessions() as s, s.begin():
        await s.execute(
            text("select set_config('app.org_id', :v, true)"), {"v": str(everyone.org_a)}
        )
        stored = await s.scalar(select(Invitation.token_hash))
    assert stored == hash_token(token)
    # The list never shows the token or the link.
    listed = (await client.get(url(everyone))).json()
    assert [i["id"] for i in listed] == [invitation["id"]]
    assert token not in str(listed) and "link" not in listed[0]


async def test_admin_cannot_invite_an_owner(
    everyone: World,
    client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")
    headers = await sign_in(client, "carol@example.com")

    await invite(client, everyone, headers, "a@example.com", "admin")
    response = await client.post(
        url(everyone), json={"email": "o@example.com", "role": "owner"}, headers=headers
    )

    assert response.status_code == 403


async def test_members_and_non_members_cannot_manage_invitations(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    member = await sign_in(client, "carol@example.com")  # member of A
    outsider = await sign_in(other_client, "bob@example.com")  # not in A
    body = {"email": "x@example.com", "role": "member"}

    assert (await client.post(url(everyone), json=body, headers=member)).status_code == 403
    assert (await client.get(url(everyone))).status_code == 403
    assert (await other_client.post(url(everyone), json=body, headers=outsider)).status_code == 404
    assert (await other_client.get(url(everyone))).status_code == 404


async def test_inviting_a_member_is_a_conflict(everyone: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")

    response = await client.post(
        url(everyone), json={"email": "CAROL@example.com", "role": "admin"}, headers=headers
    )

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "already_member"}}


@pytest.mark.parametrize("email", ["not-an-email", "a@b", "a\x00@b.c"])
async def test_invalid_email_is_rejected(everyone: World, client: AsyncClient, email: str) -> None:
    headers = await sign_in(client, "alice@example.com")
    response = await client.post(
        url(everyone), json={"email": email, "role": "member"}, headers=headers
    )
    assert response.status_code == 422


async def test_new_invitation_for_the_same_email_revokes_the_pending_one(
    everyone: World, client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    first = (await invite(client, everyone, headers, "new@example.com"))["invitation"]
    other = (await invite(client, everyone, headers, "other@example.com"))["invitation"]

    second = (await invite(client, everyone, headers, "new@example.com", "admin"))["invitation"]

    statuses = {i["id"]: i["status"] for i in (await client.get(url(everyone))).json()}
    assert statuses == {first["id"]: "revoked", other["id"]: "pending", second["id"]: "pending"}


async def test_revoke(everyone: World, client: AsyncClient, other_client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")
    invitation = (await invite(client, everyone, headers, "new@example.com"))["invitation"]
    target = url(everyone, invitation["id"])

    # Another organization's owner does not see it.
    bob = await sign_in(other_client, "bob@example.com")
    other_org = f"/api/orgs/{everyone.org_b}/invitations/{invitation['id']}"
    assert (await other_client.delete(other_org, headers=bob)).status_code == 404

    assert (await client.delete(target, headers=headers)).status_code == 204
    assert [i["status"] for i in (await client.get(url(everyone))).json()] == ["revoked"]
    # Only pending invitations can be revoked.
    assert (await client.delete(target, headers=headers)).status_code == 404
    assert (
        await client.delete(url(everyone, str(uuid.uuid4())), headers=headers)
    ).status_code == 404


async def test_admin_cannot_revoke_an_owner_invitation(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    owner = await sign_in(client, "alice@example.com")
    invitation = (await invite(client, everyone, owner, "o@example.com", "owner"))["invitation"]
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")
    admin = await sign_in(other_client, "carol@example.com")

    response = await other_client.delete(url(everyone, invitation["id"]), headers=admin)

    assert response.status_code == 403


async def test_admin_cannot_replace_an_owner_invitation_by_reinviting(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    # Security review of PR #11, M1: re-inviting revokes, so it needs the right to revoke.
    owner = await sign_in(client, "alice@example.com")
    original = (await invite(client, everyone, owner, "cfo@example.com", "owner"))["invitation"]
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")
    admin = await sign_in(other_client, "carol@example.com")

    response = await other_client.post(
        url(everyone), json={"email": "cfo@example.com", "role": "member"}, headers=admin
    )

    assert response.status_code == 403
    listed = (await client.get(url(everyone))).json()
    assert [(i["id"], i["status"]) for i in listed] == [(original["id"], "pending")]


async def test_list_keeps_ended_invitations_for_one_lifetime_and_hides_accepted(
    everyone: World, client: AsyncClient, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    headers = await sign_in(client, "alice@example.com")
    ids = {
        name: (await invite(client, everyone, headers, f"{name}@example.com"))["invitation"]["id"]
        for name in ("pending", "expired", "old", "accepted")
    }
    now = utc_now()
    async with app_sessions() as s, s.begin():
        await s.execute(
            text("select set_config('app.org_id', :v, true)"), {"v": str(everyone.org_a)}
        )
        for name, values in (
            ("expired", {"expires_at": now - timedelta(days=1)}),
            ("old", {"expires_at": now - timedelta(days=8)}),
            ("accepted", {"accepted_at": now}),
        ):
            await s.execute(
                update(Invitation).where(Invitation.id == uuid.UUID(ids[name])).values(**values)
            )

    statuses = {i["id"]: i["status"] for i in (await client.get(url(everyone))).json()}

    assert statuses == {ids["pending"]: "pending", ids["expired"]: "expired"}


async def test_creating_an_invitation_needs_recent_authentication(
    everyone: World, client: AsyncClient, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    # Security review of PR #11, M2: otherwise a stolen session mints an owner invitation,
    # accepts it and keeps an owner account of its own, sidestepping the re-auth on PATCH.
    headers = await sign_in(client, "alice@example.com")
    async with app_sessions() as s, s.begin():
        await s.execute(
            update(UserSession).values(reauthenticated_at=func.now() - timedelta(minutes=16))
        )

    response = await client.post(
        url(everyone), json={"email": "x@example.com", "role": "member"}, headers=headers
    )

    assert response.status_code == 403
    assert response.json() == {"error": {"code": "reauthentication_required"}}
