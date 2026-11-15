"""Membership pre-check and the second check before writing (third security review of PR #12, L3).

A route that pre-checks membership in its own short transaction (to hold no pooled
connection while it waits on the client) must check membership AND role again when its
request transaction starts: a demotion while it waited must be caught.
"""

import inspect

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.errors import Forbidden, NotFound
from benchpress_api.main import create_app
from benchpress_api.org_access import PRECHECKS, enter_checked
from benchpress_api.settings import Settings
from benchpress_api.tenancy import Role, enter_user_context

from world import World

Sessions = async_sessionmaker[AsyncSession]


@pytest.mark.anyio
@pytest.mark.usefixtures("clean_db")
async def test_enter_checked_checks_membership_and_role(
    world: World, app_sessions: Sessions
) -> None:
    async with app_sessions() as s, s.begin():
        ctx = await enter_checked(
            s, await enter_user_context(s, world.alice), world.org_a, Role.OWNER
        )
        assert (ctx.org_id, ctx.role) == (world.org_a, Role.OWNER)
    with pytest.raises(Forbidden):  # carol is a member of A, not an admin
        async with app_sessions() as s, s.begin():
            await enter_checked(
                s, await enter_user_context(s, world.carol), world.org_a, Role.ADMIN
            )
    with pytest.raises(NotFound):  # bob is not in A at all
        async with app_sessions() as s, s.begin():
            await enter_checked(s, await enter_user_context(s, world.bob), world.org_a, Role.MEMBER)


def test_every_route_with_a_precheck_calls_enter_checked() -> None:
    routes = [
        ctx.original_route
        for ctx in iter_route_contexts(create_app(Settings(environment="dev")).routes)
        if isinstance(ctx.original_route, APIRoute)
    ]
    prechecked = [
        route for route in routes if PRECHECKS & {d.call for d in route.dependant.dependencies}
    ]
    assert [r.name for r in prechecked] == ["upload_dataset"]  # guard: not vacuous
    for route in prechecked:
        assert "enter_checked(" in inspect.getsource(route.endpoint), route.name
