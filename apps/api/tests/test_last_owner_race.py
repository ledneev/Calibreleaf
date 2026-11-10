"""Two owners demote each other at the same moment (ADR-0004, "Защита последнего owner").

A naive "is this the last owner?" check sees two owners in both transactions and lets both
through. The organization row lock serializes them: exactly one change succeeds, the
other gets `last_owner`. The control run without the lock shows the race is real, so the
main test can fail.
"""

import asyncio
from collections.abc import Awaitable, Callable

import anyio
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.errors import Forbidden, LastOwner
from benchpress_api.models import Membership
from benchpress_api.repositories import organizations
from benchpress_api.services import members
from benchpress_api.tenancy import OrgContext, Role, enter_org_context, enter_user_context

from world import World, add_member, set_role

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("clean_db")]


async def _owners_of_a(sessions: async_sessionmaker[AsyncSession], world: World) -> int:
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(world.org_a)})
        query = select(func.count()).select_from(Membership).where(Membership.role == "owner")
        return await s.scalar(query) or 0


@pytest.mark.parametrize("locked", [True, False], ids=["with-lock", "control-without-lock"])
async def test_concurrent_demotion_of_the_last_two_owners(
    world: World,
    app_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    locked: bool,
) -> None:
    await add_member(app_sessions, world.org_a, world.bob, "owner")  # A: alice + bob owners
    barrier = asyncio.Barrier(2)
    original_lock: Callable[[AsyncSession, OrgContext], Awaitable[None]] = organizations.lock

    async def lock_after_both_checked(db: AsyncSession, ctx: OrgContext) -> None:
        # Both transactions have passed the pre-lock checks and seen two owners.
        await barrier.wait()
        if locked:
            await original_lock(db, ctx)

    monkeypatch.setattr(organizations, "lock", lock_after_both_checked)
    outcomes: list[str] = []

    async def demote(actor_email: str) -> None:
        actor, target = (
            (world.alice, world.bob) if actor_email == "alice" else (world.bob, world.alice)
        )
        try:
            async with app_sessions() as s, s.begin():
                user = await enter_user_context(s, actor)
                ctx = await enter_org_context(s, user, world.org_a)
                await members.change_role(s, ctx, target, Role.ADMIN)
            outcomes.append("ok")
        except LastOwner:
            outcomes.append("last_owner")

    with anyio.fail_after(20):
        async with anyio.create_task_group() as tg:
            tg.start_soon(demote, "alice")
            tg.start_soon(demote, "bob")

    if locked:
        assert sorted(outcomes) == ["last_owner", "ok"]
        assert await _owners_of_a(app_sessions, world) == 1
    else:
        # Without the lock both pass and the organization is left without an owner.
        assert outcomes == ["ok", "ok"]
        assert await _owners_of_a(app_sessions, world) == 0


@pytest.mark.parametrize("action", ["remove", "promote"])
async def test_an_actor_demoted_while_waiting_for_the_lock_is_refused(
    world: World,
    app_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    # Security review of PR #11, L2: the permission check with the roles read under the
    # lock. carol passes the pre-lock check as admin, is demoted to member while waiting,
    # and must then be refused.
    await set_role(app_sessions, world.org_a, world.carol, "admin")
    await add_member(app_sessions, world.org_a, world.bob, "member")
    original_lock: Callable[[AsyncSession, OrgContext], Awaitable[None]] = organizations.lock

    async def demote_carol_then_lock(db: AsyncSession, ctx: OrgContext) -> None:
        await set_role(app_sessions, world.org_a, world.carol, "member")  # committed
        await original_lock(db, ctx)

    monkeypatch.setattr(organizations, "lock", demote_carol_then_lock)

    with pytest.raises(Forbidden):
        async with app_sessions() as s, s.begin():
            user = await enter_user_context(s, world.carol)
            ctx = await enter_org_context(s, user, world.org_a)
            assert ctx.role is Role.ADMIN  # as the request saw it
            if action == "remove":
                await members.remove(s, ctx, world.bob)
            else:
                await members.change_role(s, ctx, world.bob, Role.ADMIN)

    async with app_sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(world.org_a)})
        role = await s.scalar(select(Membership.role).where(Membership.user_id == world.bob))
    assert role == "member"
