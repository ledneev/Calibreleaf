"""Membership pre-check and the second check before writing (third security review of PR #12, L3).

A route that pre-checks membership in its own short transaction (to hold no pooled
connection while it waits on the client) must check membership AND role again when its
request transaction starts: a demotion while it waited must be caught.
"""

import ast
import inspect
import textwrap
import uuid
from collections.abc import Callable, Iterator
from typing import Annotated, cast

import pytest
from fastapi import Depends, FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.auth import CsrfProtectedSession
from benchpress_api.db import DbSession
from benchpress_api.errors import Forbidden, NotFound
from benchpress_api.main import create_app
from benchpress_api.org_access import PRECHECKS, enter_checked, precheck_member
from benchpress_api.settings import Settings
from benchpress_api.tenancy import Role, enter_user_context

from world import World, set_role, sign_in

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


def _calls(dependant: Dependant) -> Iterator[Callable[..., object]]:
    """Every dependency callable, nested ones included."""
    for sub in dependant.dependencies:
        if sub.call is not None:
            yield sub.call
        yield from _calls(sub)


def _enter_checked_roles(
    endpoint: Callable[..., object], seen: set[Callable[..., object]] | None = None
) -> list[str]:
    """Collect role checks in the endpoint and its local authorization helpers."""
    if seen is None:
        seen = set()
    if endpoint in seen:
        return []
    seen.add(endpoint)
    tree = ast.parse(textwrap.dedent(inspect.getsource(endpoint)))
    roles: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if name != "enter_checked":
            module = inspect.getmodule(endpoint)
            called: object = getattr(module, func.id, None) if isinstance(func, ast.Name) else None
            if inspect.isfunction(called) and inspect.getmodule(called) is module:
                roles.extend(_enter_checked_roles(called, seen))
            continue
        role = node.args[3] if len(node.args) > 3 else None
        for keyword in node.keywords:
            if keyword.arg == "min_role":
                role = keyword.value
        if isinstance(role, ast.Attribute) and isinstance(role.value, ast.Name):
            roles.append(role.attr)
    return roles


def test_every_route_with_a_precheck_calls_enter_checked_with_its_role() -> None:
    # Fourth security review of PR #12, L5: a substring check passed for a comment, did not
    # compare the role, and missed nested pre-checks.
    routes = [
        ctx.original_route
        for ctx in iter_route_contexts(create_app(Settings(environment="dev")).routes)
        if isinstance(ctx.original_route, APIRoute)
    ]
    checked: set[str] = set()
    for route in routes:
        prechecks = cast(dict[Callable[..., object], Role], PRECHECKS)
        precheck_roles = {prechecks[c] for c in _calls(route.dependant) if c in prechecks}
        if not precheck_roles:
            continue
        checked.add(route.name)
        called = _enter_checked_roles(route.endpoint)
        assert called, f"{route.name} pre-checks membership but never calls enter_checked"
        for role in precheck_roles:
            assert role.name in called, f"{route.name}: enter_checked must re-check {role}"
    assert checked == {
        "upload_dataset",
        "create_prompt",
        "append_prompt_version",
        "create_experiment",
        "estimate_experiment",
        "create_provider_key",
        "replace_provider_key",
        "delete_provider_key",
    }


@pytest.mark.anyio
async def test_a_demotion_while_the_route_waits_is_caught(
    everyone: World, app: FastAPI, client: AsyncClient, app_sessions: Sessions
) -> None:
    # Fifth security review of PR #12, LOW-3: the AST test is a pattern match; this checks
    # the behaviour. An admin passes the pre-check, is demoted while the route waits (as an
    # upload waits for its body), and enter_checked must refuse.
    await set_role(app_sessions, everyone.org_a, everyone.carol, "admin")

    @app.post("/api/orgs/{org_id}/_test/admin-waits")
    async def admin_waits(  # pyright: ignore[reportUnusedFunction]
        org_id: uuid.UUID,
        current: CsrfProtectedSession,
        _admin: Annotated[None, Depends(precheck_member(Role.ADMIN))],
        db: DbSession,
    ) -> str:
        await set_role(app_sessions, everyone.org_a, everyone.carol, "member")  # meanwhile
        await enter_checked(db, current.user, org_id, Role.ADMIN)
        return "written"

    headers = await sign_in(client, "carol@example.com")

    response = await client.post(f"/api/orgs/{everyone.org_a}/_test/admin-waits", headers=headers)

    assert response.status_code == 403
    assert response.json() == {"error": {"code": "forbidden"}}
