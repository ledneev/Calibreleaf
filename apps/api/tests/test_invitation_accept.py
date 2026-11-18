"""Accepting invitations (ADR-0004, "Принятие приглашения под RLS")."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import cast

import anyio
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.errors import InvitationEmailMismatch, NotFound
from benchpress_api.models import Invitation, Membership, User
from benchpress_api.repositories import invitations as invitation_repository
from benchpress_api.security.passwords import PasswordHasher
from benchpress_api.services import invitations as invitation_service
from benchpress_api.services.sessions import hash_token

from world import World, invite, legacy_invitation, login, sign_in, token_of

pytestmark = pytest.mark.anyio

PREVIEW = "/api/invitations/preview"
ACCEPT_NEW = "/api/invitations/accept-new"
ACCEPT = "/api/invitations/accept"
NEW_PASSWORD = "a brand new and long passphrase"


async def _token(client: AsyncClient, world: World, email: str) -> str:
    headers = await sign_in(client, "alice@example.com")
    return token_of((await invite(client, world, headers, email))["link"])


async def _accept_new(
    client: AsyncClient, token: str, email: str = "new@example.com", password: str = NEW_PASSWORD
) -> Response:
    return await client.post(
        ACCEPT_NEW, json={"token": token, "email": email, "password": password}
    )


async def _users(sessions: async_sessionmaker[AsyncSession], email: str) -> int:
    async with sessions() as s:
        return (
            await s.scalar(select(func.count()).select_from(User).where(User.email == email)) or 0
        )


async def _members_of_a(sessions: async_sessionmaker[AsyncSession], world: World) -> set[uuid.UUID]:
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(world.org_a)})
        return set((await s.scalars(select(Membership.user_id))).all())


async def _still_pending(client: AsyncClient, token: str) -> bool:
    return (await client.post(PREVIEW, json={"token": token})).status_code == 200


# ---------------------------------------------------------------- new account


async def test_new_account_lifecycle_and_single_use(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    make_client: Callable[..., Awaitable[AsyncClient]],
) -> None:
    token = await _token(client, everyone, "new@example.com")

    response = await _accept_new(other_client, token, email=" NEW@example.com ")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["email"] == "new@example.com"
    assert body["organizations"] == [{"id": str(everyone.org_a), "name": "A", "role": "member"}]
    # Signed in right away, and the password works for a later login.
    assert (await other_client.get("/api/auth/session")).status_code == 200
    third = await make_client()
    assert (await login(third, "new@example.com", NEW_PASSWORD)).status_code == 200
    # Single use: the token is gone for preview and for both ways of accepting.
    assert (await third.post(PREVIEW, json={"token": token})).status_code == 404
    assert (await _accept_new(third, token, email="new@example.com")).status_code == 404


async def test_new_account_with_another_email_is_a_mismatch_and_uses_nothing(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    token = await _token(client, everyone, "new@example.com")

    response = await _accept_new(other_client, token, email="typo@example.com")

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "invitation_email_mismatch"}}
    assert await _users(app_sessions, "typo@example.com") == 0
    assert await _still_pending(other_client, token)


async def test_existing_account_must_sign_in_instead(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    token = await _token(client, everyone, "bob@example.com")

    response = await _accept_new(other_client, token, email="bob@example.com")

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "email_taken"}}
    assert await _still_pending(other_client, token)
    # The way that works: sign in as bob, then accept.
    headers = await sign_in(other_client, "bob@example.com")
    accepted = await other_client.post(ACCEPT, json={"token": token}, headers=headers)
    assert accepted.status_code == 200
    assert everyone.bob in await _members_of_a(app_sessions, everyone)


async def test_weak_password_is_rejected_and_uses_nothing(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    token = await _token(client, everyone, "new@example.com")

    response = await _accept_new(other_client, token, password="short")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "weak_password"
    assert await _still_pending(other_client, token)


async def test_a_bad_token_costs_no_password_hashing(
    everyone: World, app: FastAPI, other_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    hasher = cast(PasswordHasher, app.state.password_hasher)
    calls: list[str] = []
    original = hasher.hash

    async def spy(password: str) -> str:
        calls.append(password)
        return await original(password)

    monkeypatch.setattr(hasher, "hash", spy)

    response = await _accept_new(other_client, "made-up-token")

    assert response.status_code == 404
    assert calls == []


async def test_cross_site_accept_new_is_rejected(
    everyone: World, client: AsyncClient, bare_client: AsyncClient
) -> None:
    token = await _token(client, everyone, "new@example.com")

    response = await bare_client.post(
        ACCEPT_NEW,
        json={"token": token, "email": "new@example.com", "password": NEW_PASSWORD},
        headers={"Sec-Fetch-Site": "cross-site"},
    )

    assert response.status_code == 403


# ---------------------------------------------------------------- signed-in account


async def test_signed_in_account_accepts(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    token = await _token(client, everyone, "bob@example.com")
    headers = await sign_in(other_client, "bob@example.com")

    response = await other_client.post(ACCEPT, json={"token": token}, headers=headers)

    assert response.status_code == 200
    assert response.json() == {"id": str(everyone.org_a), "name": "A", "role": "member"}
    orgs = {o["name"]: o["role"] for o in (await other_client.get("/api/orgs")).json()}
    assert orgs == {"A": "member", "B": "owner"}
    assert (
        await other_client.post(ACCEPT, json={"token": token}, headers=headers)
    ).status_code == 404


async def test_accept_needs_a_session(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    token = await _token(client, everyone, "bob@example.com")

    response = await other_client.post(ACCEPT, json={"token": token})

    assert response.status_code == 401
    assert await _still_pending(other_client, token)


async def test_another_signed_in_account_is_a_mismatch_and_uses_nothing(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    token = await _token(client, everyone, "dave@example.com")
    headers = await sign_in(other_client, "bob@example.com")

    response = await other_client.post(ACCEPT, json={"token": token}, headers=headers)

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "invitation_email_mismatch"}}
    assert await _still_pending(other_client, token)


async def test_already_a_member_uses_nothing(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    token = await _token(client, everyone, "bob@example.com")
    async with app_sessions() as s, s.begin():  # bob joined by another way meanwhile
        await s.execute(
            text("select set_config('app.org_id', :v, true)"), {"v": str(everyone.org_a)}
        )
        s.add(Membership(org_id=everyone.org_a, user_id=everyone.bob, role="member"))
    headers = await sign_in(other_client, "bob@example.com")

    response = await other_client.post(ACCEPT, json={"token": token}, headers=headers)

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "already_member"}}
    assert await _still_pending(other_client, token)


# ---------------------------------------------------------------- races


async def test_concurrent_accepts_of_one_token_succeed_once(
    everyone: World,
    client: AsyncClient,
    make_client: Callable[..., Awaitable[AsyncClient]],
    app_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = await _token(client, everyone, "bob@example.com")
    browsers = [await make_client(), await make_client()]
    headers = [await sign_in(b, "bob@example.com") for b in browsers]
    statuses: list[int] = []
    # Both requests have found the pending invitation before either goes on, so the
    # conditional UPDATE decides (security review of PR #11, L1).
    barrier = asyncio.Barrier(2)
    original = invitation_service.open_by_token

    async def open_together(db: AsyncSession, token: str, *, now: datetime) -> Invitation:
        invitation = await original(db, token, now=now)
        await barrier.wait()
        return invitation

    monkeypatch.setattr(invitation_service, "open_by_token", open_together)

    async def accept(i: int) -> None:
        response = await browsers[i].post(ACCEPT, json={"token": token}, headers=headers[i])
        statuses.append(response.status_code)

    with anyio.fail_after(20):
        async with anyio.create_task_group() as tg:
            tg.start_soon(accept, 0)
            tg.start_soon(accept, 1)

    # The loser finds the invitation used (404) or bob already a member (409).
    assert statuses.count(200) == 1
    assert set(statuses) <= {200, 404, 409}
    assert everyone.bob in await _members_of_a(app_sessions, everyone)


async def test_mark_accepted_does_not_touch_a_used_invitation(
    everyone: World, client: AsyncClient, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    await _token(client, everyone, "new@example.com")
    async with app_sessions() as s, s.begin():
        await s.execute(
            text("select set_config('app.org_id', :v, true)"), {"v": str(everyone.org_a)}
        )
        invitation = await s.scalar(select(Invitation))
        assert invitation is not None
        now = utc_now()
        assert await invitation_repository.mark_accepted(s, invitation, now) is True
        assert await invitation_repository.mark_accepted(s, invitation, now) is False


async def test_concurrent_new_accounts_from_one_token_create_one_user(
    everyone: World,
    client: AsyncClient,
    make_client: Callable[..., Awaitable[AsyncClient]],
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    token = await _token(client, everyone, "new@example.com")
    browsers = [await make_client(), await make_client()]
    statuses: list[int] = []

    async def accept(i: int) -> None:
        statuses.append((await _accept_new(browsers[i], token)).status_code)

    async with anyio.create_task_group() as tg:
        tg.start_soon(accept, 0)
        tg.start_soon(accept, 1)

    # The loser hits the used invitation (404) or the unique e-mail (409), never a 500.
    assert statuses.count(200) == 1
    assert set(statuses) <= {200, 404, 409}
    assert await _users(app_sessions, "new@example.com") == 1


async def test_one_password_hash_per_token_at_a_time(
    everyone: World,
    app: FastAPI,
    client: AsyncClient,
    other_client: AsyncClient,
    bare_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Both browsers must use the same app (make_client builds new ones, with their own
    # hasher and in-flight set).
    # Security review of PR #11, L5: a burst of accept-new with one valid token must not
    # run a hash each and fill the slots that login shares.
    token = await _token(client, everyone, "new@example.com")
    hasher = cast(PasswordHasher, app.state.password_hasher)
    original = hasher.hash
    hashing, release = anyio.Event(), anyio.Event()
    calls: list[str] = []

    async def slow_hash(password: str) -> str:
        calls.append(password)
        hashing.set()
        await release.wait()
        return await original(password)

    monkeypatch.setattr(hasher, "hash", slow_hash)
    first: list[Response] = []
    second: list[Response] = []

    async def run_first() -> None:
        first.append(await _accept_new(other_client, token))

    with anyio.fail_after(20):
        async with anyio.create_task_group() as tg:
            tg.start_soon(run_first)
            await hashing.wait()
            second.append(
                await bare_client.post(
                    ACCEPT_NEW,
                    json={"token": token, "email": "new@example.com", "password": NEW_PASSWORD},
                    headers={"Sec-Fetch-Site": "same-origin"},
                )
            )
            release.set()

    assert second[0].status_code == 503
    assert second[0].json() == {"error": {"code": "hashing_busy"}}
    assert second[0].headers["Retry-After"] == "1"
    assert first[0].status_code == 200
    assert len(calls) == 1


# ---------------------------------------------------------------- wrong e-mails (ADR-0004)


async def _mismatches(
    sessions: async_sessionmaker[AsyncSession], world: World, token: str
) -> tuple[int, bool]:
    """The invitation's count of wrong e-mails and whether it is revoked."""
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(world.org_a)})
        row = (
            await s.execute(
                select(Invitation.email_mismatches, Invitation.revoked_at).where(
                    Invitation.token_hash == hash_token(token)
                )
            )
        ).one()
    return row[0], row[1] is not None


async def test_four_wrong_emails_then_the_right_one_joins(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    token = await _token(client, everyone, "new@example.com")
    for attempt in range(4):
        wrong = await _accept_new(other_client, token, email=f"guess{attempt}@example.com")
        assert wrong.status_code == 409

    assert await _mismatches(app_sessions, everyone, token) == (4, False)
    assert (await _accept_new(other_client, token)).status_code == 200


async def test_the_fifth_wrong_email_revokes_the_invitation(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    token = await _token(client, everyone, "new@example.com")
    answers = [
        (await _accept_new(other_client, token, email=f"guess{n}@example.com")).status_code
        for n in range(6)
    ]

    # Five times the mismatch, then the link is like a revoked one.
    assert answers == [409, 409, 409, 409, 409, 404]
    assert await _mismatches(app_sessions, everyone, token) == (5, True)
    assert (await _accept_new(other_client, token)).status_code == 404
    assert not await _still_pending(other_client, token)
    assert await _users(app_sessions, "new@example.com") == 0
    # The inviter sees why and invites again.
    listed = (await client.get(f"/api/orgs/{everyone.org_a}/invitations")).json()
    assert [i["status"] for i in listed] == ["revoked"]


async def test_the_right_email_and_a_taken_one_count_nothing(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    taken = await _token(client, everyone, "bob@example.com")
    assert (await _accept_new(other_client, taken, email="bob@example.com")).status_code == 409
    assert await _mismatches(app_sessions, everyone, taken) == (0, False)

    token = await _token(client, everyone, "new@example.com")
    assert (await _accept_new(other_client, token)).status_code == 200


async def test_a_signed_in_account_with_another_email_counts_nothing(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    # Its e-mail cannot be chosen, so this path cannot guess; counting it would only let
    # the invitee burn their own link by being signed in as someone else.
    token = await _token(client, everyone, "dave@example.com")
    headers = await sign_in(other_client, "bob@example.com")
    for _ in range(6):
        response = await other_client.post(ACCEPT, json={"token": token}, headers=headers)
        assert response.status_code == 409

    assert await _mismatches(app_sessions, everyone, token) == (0, False)


async def test_concurrent_wrong_emails_count_each_and_stop_at_the_limit(
    everyone: World,
    client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    # Below the route's one-hash-per-token hold, which would turn parallel requests into 503:
    # many processes could still send them at once. A read-then-write count would lose
    # increments here; more than five 409s would let a sixth guess through.
    token = await _token(client, everyone, "new@example.com")
    now = utc_now()

    async def guess(n: int) -> str:
        try:
            await invitation_service.check_new_account(
                app_sessions, token, f"guess{n}@example.com", now=now, max_email_mismatches=5
            )
        except InvitationEmailMismatch:
            return "mismatch"
        except NotFound:
            return "not_found"
        return "ok"

    results = await asyncio.gather(*(guess(n) for n in range(12)))

    assert sorted(results) == ["mismatch"] * 5 + ["not_found"] * 7
    assert await _mismatches(app_sessions, everyone, token) == (5, True)


async def test_an_old_admin_invitation_grants_member_only(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    # Security review LOW-1: a pending admin or owner invitation from before member-only
    # invitations must not grant its role on either path.
    token_new = "legacy-new-" + "x" * 32
    token_bob = "legacy-bob-" + "y" * 32
    for email, token in (("new@example.com", token_new), ("bob@example.com", token_bob)):
        await legacy_invitation(
            app_sessions, everyone.org_a, email, "owner", everyone.alice, token=token
        )

    preview = (await other_client.post(PREVIEW, json={"token": token_new})).json()
    assert preview["role"] == "member"
    created = await _accept_new(other_client, token_new)
    assert created.status_code == 200, created.text
    assert created.json()["organizations"][0]["role"] == "member"

    headers = await sign_in(client, "bob@example.com")
    accepted = await client.post(ACCEPT, json={"token": token_bob}, headers=headers)
    assert accepted.json()["role"] == "member"
    orgs = {o["name"]: o["role"] for o in (await client.get("/api/orgs")).json()}
    assert orgs["A"] == "member"
