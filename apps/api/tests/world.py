"""Two organizations and three users, seeded as benchpress_app with the right context."""

import secrets
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from httpx import AsyncClient, Response
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.models import Invitation, Membership, Organization, User
from benchpress_api.services.sessions import hash_token

PASSWORD = "correct horse battery staple"

# make_client fixture: (client_ip="203.0.113.7", **setting_overrides) -> AsyncClient
ClientFactory = Callable[..., Awaitable[AsyncClient]]


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


async def sign_in(client: AsyncClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    """Log in and return the headers an authenticated SPA request carries."""
    response = await login(client, email, password)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


@dataclass(frozen=True)
class World:
    org_a: uuid.UUID
    org_b: uuid.UUID
    alice: uuid.UUID  # owner of A only
    bob: uuid.UUID  # owner of B only
    carol: uuid.UUID  # member of A and B


async def seed_world(sessions: async_sessionmaker[AsyncSession]) -> World:
    w = World(*(uuid.uuid4() for _ in range(5)))
    async with sessions() as s, s.begin():
        s.add_all(
            User(id=uid, email=f"{name}@example.com", password_hash="x")
            for uid, name in ((w.alice, "alice"), (w.bob, "bob"), (w.carol, "carol"))
        )
    for org_id, name, owner in ((w.org_a, "A", w.alice), (w.org_b, "B", w.bob)):
        async with sessions() as s, s.begin():
            # Inserting under the organization's own context exercises the INSERT policies.
            await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
            s.add(Organization(id=org_id, name=name))
            await s.flush()
            s.add_all(
                [
                    Membership(org_id=org_id, user_id=owner, role="owner"),
                    Membership(org_id=org_id, user_id=w.carol, role="member"),
                ]
            )
    return w


async def set_password_hash(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, password_hash: str
) -> None:
    async with sessions() as s, s.begin():
        await s.execute(update(User).where(User.id == user_id).values(password_hash=password_hash))


async def set_role(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, user_id: uuid.UUID, role: str
) -> None:
    """Change a membership role directly, under the organization's own context."""
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
        await s.execute(
            update(Membership)
            .where(Membership.org_id == org_id, Membership.user_id == user_id)
            .values(role=role)
        )


def invitations_url(org_id: uuid.UUID) -> str:
    return f"/api/orgs/{org_id}/invitations"


async def invite(client: AsyncClient, world: World, headers: dict[str, str], email: str) -> Any:
    """Invite into org A as the signed-in user; returns the 201 body (invitation + link)."""
    response = await client.post(
        invitations_url(world.org_a), json={"email": email}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()


def token_of(link: str) -> str:
    fragment = urlsplit(link).fragment
    assert fragment.startswith("token=")
    return fragment.removeprefix("token=")


async def add_member(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, user_id: uuid.UUID, role: str
) -> None:
    """Add a membership directly, under the organization's own context."""
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
        s.add(Membership(org_id=org_id, user_id=user_id, role=role))


async def legacy_invitation(
    sessions: async_sessionmaker[AsyncSession],
    org_id: uuid.UUID,
    email: str,
    role: str,
    invited_by: uuid.UUID,
    *,
    token: str | None = None,
) -> uuid.UUID:
    """A pending invitation with a role above member, as created before invitations became
    member-only (ADR-0004). The API cannot create one any more; rows may remain."""
    invitation_id = uuid.uuid4()
    now = utc_now()
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
        s.add(
            Invitation(
                id=invitation_id,
                org_id=org_id,
                email=email,
                role=role,
                token_hash=hash_token(token or secrets.token_urlsafe(32)),
                invited_by=invited_by,
                created_at=now,
                expires_at=now + timedelta(days=1),
            )
        )
    return invitation_id
