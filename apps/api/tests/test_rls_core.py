"""Row-level security on the core tables, tested directly in the database (ADR-0004).

Everything runs as benchpress_app, including the seed data: inserting with the right
context also exercises the INSERT policies.
"""

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api.errors import NotFound
from benchpress_api.models import Membership, Organization, User
from benchpress_api.repositories import organizations
from benchpress_api.tenancy import (
    OrgContext,
    Role,
    TenantContextMissing,
    enter_org_context,
    enter_user_context,
)

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("clean_db")]

SET_CONFIG = text("select set_config(:name, :value, true)")


@dataclass(frozen=True)
class World:
    org_a: uuid.UUID
    org_b: uuid.UUID
    alice: uuid.UUID  # owner of A only
    bob: uuid.UUID  # owner of B only
    carol: uuid.UUID  # member of A and B


async def _set(session: AsyncSession, name: str, value: uuid.UUID) -> None:
    await session.execute(SET_CONFIG, {"name": name, "value": str(value)})


async def _count(session: AsyncSession, model: type[Organization] | type[Membership]) -> int:
    return (await session.scalar(select(func.count()).select_from(model))) or 0


@pytest.fixture
async def world(app_sessions: async_sessionmaker[AsyncSession]) -> World:
    w = World(*(uuid.uuid4() for _ in range(5)))
    async with app_sessions() as s, s.begin():
        s.add_all(
            User(id=uid, email=f"{name}@example.com", password_hash="x")
            for uid, name in ((w.alice, "alice"), (w.bob, "bob"), (w.carol, "carol"))
        )
    for org_id, name, owner in ((w.org_a, "A", w.alice), (w.org_b, "B", w.bob)):
        async with app_sessions() as s, s.begin():
            await _set(s, "app.org_id", org_id)
            s.add(Organization(id=org_id, name=name))
            await s.flush()
            s.add_all(
                [
                    Membership(org_id=org_id, user_id=owner, role="owner"),
                    Membership(org_id=org_id, user_id=w.carol, role="member"),
                ]
            )
    return w


async def test_without_context_nothing_is_visible(
    world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with app_sessions() as s:
        assert await _count(s, Organization) == 0
        assert await _count(s, Membership) == 0


async def test_context_ends_with_transaction_and_empty_setting_means_unset(
    world: World, app_engine: AsyncEngine
) -> None:
    # One connection throughout, so the second transaction reuses the same backend.
    async with app_engine.connect() as conn:
        async with conn.begin():
            await conn.execute(SET_CONFIG, {"name": "app.org_id", "value": str(world.org_a)})
            assert await conn.scalar(text("select count(*) from organizations")) == 1

        # After a transaction that used set_config(..., true) the setting reads as ''
        # rather than NULL; the policies' nullif must turn that into "no rows", not an
        # invalid-uuid error (ADR-0004, source 24).
        assert await conn.scalar(text("select current_setting('app.org_id', true)")) == ""
        assert await conn.scalar(text("select count(*) from organizations")) == 0
        assert await conn.scalar(text("select count(*) from memberships")) == 0


async def test_commit_mid_request_drops_the_context(
    world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with app_sessions() as s:
        await _set(s, "app.org_id", world.org_a)
        assert await _count(s, Organization) == 1
        await s.commit()
        assert await _count(s, Organization) == 0


async def test_org_context_sees_and_writes_only_its_organization(
    world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with app_sessions() as s, s.begin():
        # Organization context only, no user: isolates the org_id policies.
        await _set(s, "app.org_id", world.org_a)
        assert (await s.scalars(select(Organization.id))).all() == [world.org_a]
        assert set((await s.scalars(select(Membership.org_id))).all()) == {world.org_a}

        updated = await s.scalars(
            update(Membership)
            .where(Membership.org_id == world.org_b)
            .values(role="admin")
            .returning(Membership.user_id)
        )
        assert updated.all() == []
        deleted = await s.scalars(
            delete(Organization).where(Organization.id == world.org_b).returning(Organization.id)
        )
        assert deleted.all() == []

    async with app_sessions() as s, s.begin():
        await _set(s, "app.org_id", world.org_a)
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.execute(
                text("insert into memberships (org_id, user_id, role) values (:b, :u, 'owner')"),
                {"b": world.org_b, "u": world.alice},
            )

    async with app_sessions() as s, s.begin():
        await _set(s, "app.org_id", world.org_b)
        roles = (await s.scalars(select(Membership.role).order_by(Membership.role))).all()
        assert roles == ["member", "owner"]


async def test_my_organizations_without_org_context(
    world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with app_sessions() as s, s.begin():
        carol = await enter_user_context(s, world.carol)
        orgs = await organizations.list_for_user(s, carol)
        assert [(o.id, o.role) for o in orgs] == [
            (world.org_a, Role.MEMBER),
            (world.org_b, Role.MEMBER),
        ]

    async with app_sessions() as s, s.begin():
        alice = await enter_user_context(s, world.alice)
        assert [o.id for o in await organizations.list_for_user(s, alice)] == [world.org_a]
        # Without the code-level filter the policies alone still limit what is visible.
        assert (await s.scalars(select(Organization.id))).all() == [world.org_a]
        assert (await s.scalars(select(Membership.user_id))).all() == [world.alice]

    async with app_sessions() as s, s.begin():
        await enter_user_context(s, world.alice)
        # The "own memberships" policy is read-only: it cannot be used to join B.
        with pytest.raises(DBAPIError, match="row-level security"):
            await s.execute(
                text("insert into memberships (org_id, user_id, role) values (:b, :u, 'owner')"),
                {"b": world.org_b, "u": world.alice},
            )


async def test_enter_org_context_rejects_non_members(
    world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with app_sessions() as s, s.begin():
        alice = await enter_user_context(s, world.alice)
        with pytest.raises(NotFound):
            await enter_org_context(s, alice, world.org_b)
        # NULL on a fresh connection, '' on a pooled one that used set_config before.
        assert not await s.scalar(text("select current_setting('app.org_id', true)"))

        ctx = await enter_org_context(s, alice, world.org_a)
        assert ctx == OrgContext(org_id=world.org_a, user_id=world.alice, role=Role.OWNER)
        assert (await organizations.get(s, ctx)).name == "A"


async def test_lock_needs_the_org_context_not_just_membership(
    world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with app_sessions() as s, s.begin():
        alice = await enter_user_context(s, world.alice)
        ctx = await enter_org_context(s, alice, world.org_a)
        await organizations.lock(s, ctx)

    async with app_sessions() as s, s.begin():
        await enter_user_context(s, world.alice)
        # A context object without app.org_id set: the row is readable through the
        # membership policy, but FOR UPDATE also applies the UPDATE policy and drops it.
        forged = OrgContext(org_id=world.org_a, user_id=world.alice, role=Role.OWNER)
        assert (await organizations.get(s, forged)).id == world.org_a
        with pytest.raises(TenantContextMissing):
            await organizations.lock(s, forged)
