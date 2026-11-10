"""Guarantees over the whole route table, so a new endpoint cannot silently skip them."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.auth import require_csrf_token
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.main import create_app
from benchpress_api.models import User, UserSession
from benchpress_api.org_access import MEMBERSHIP_CHECKS
from benchpress_api.security.csrf import SAFE_METHODS
from benchpress_api.settings import Settings

from world import World, sign_in

# Unsafe routes that cannot carry a session-bound token, each with its reason.
CSRF_EXEMPT = {
    "login": "no session yet; covered by Fetch Metadata (login CSRF)",
    "preview_invitation": "no session needed, READ ONLY; covered by Fetch Metadata",
    "accept_invitation_new_account": "no session yet (creates one, like login); Fetch Metadata",
}


@dataclass(frozen=True)
class _Route:
    name: str
    path: str
    methods: frozenset[str]
    dependant: Dependant


def _api_routes() -> list[_Route]:
    # FastAPI 0.162 keeps included routers as _IncludedRouter entries in app.routes;
    # iter_route_contexts flattens them the same way OpenAPI generation does.
    routes = [
        _Route(
            name=cast(str, ctx.name),
            path=cast(str, ctx.path),
            methods=frozenset(ctx.methods or ()),
            dependant=cast(Dependant, ctx.dependant),
        )
        for ctx in iter_route_contexts(create_app(Settings(environment="dev")).routes)
        if isinstance(ctx.original_route, APIRoute)
    ]
    # Guard against the check passing on an empty or partial list.
    assert {"login", "logout", "get_organization"} <= {r.name for r in routes}
    return routes


def _calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for sub in dependant.dependencies:
        if sub.call is not None:
            yield sub.call
        yield from _calls(sub)


def test_every_unsafe_route_checks_the_csrf_token() -> None:
    missing = [
        f"{sorted(r.methods)} {r.path} ({r.name})"
        for r in _api_routes()
        if r.methods - SAFE_METHODS
        and r.name not in CSRF_EXEMPT
        and require_csrf_token not in set(_calls(r.dependant))
    ]
    assert not missing, f"Use CsrfProtectedSession on these routes: {missing}"


def test_csrf_exemptions_are_real_routes() -> None:
    names = {r.name for r in _api_routes()}
    assert set(CSRF_EXEMPT) <= names


def test_every_org_route_checks_membership() -> None:
    missing = [
        f"{r.path} ({r.name})"
        for r in _api_routes()
        if "{org_id}" in r.path and not MEMBERSHIP_CHECKS & set(_calls(r.dependant))
    ]
    assert not missing, f"Use MemberContext / AdminContext / OwnerContext: {missing}"


@pytest.mark.anyio
async def test_get_requests_cannot_write(
    app: FastAPI, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    @app.get("/_test/sneaky-write")
    async def sneaky(db: DbSession) -> str:
        try:
            await db.execute(text("insert into users (email, password_hash) values ('x@y.z', 'x')"))
        except DBAPIError as exc:
            return str(exc.orig)
        return "written"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/_test/sneaky-write")

    # Rejected by Postgres for the right reason, not by some unrelated failure.
    assert "read-only transaction" in response.json()
    async with app_sessions() as s:
        assert await s.scalar(select(func.count()).select_from(User)) == 0


@pytest.mark.anyio
async def test_session_touch_still_works_on_get(
    alice: World, client: AsyncClient, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, "alice@example.com")
    stale = utc_now() - timedelta(minutes=10)
    async with app_sessions() as s, s.begin():
        await s.execute(update(UserSession).values(last_seen_at=stale))

    assert (await client.get("/api/auth/session")).status_code == 200

    async with app_sessions() as s:
        last_seen = await s.scalar(select(UserSession.last_seen_at))
    assert last_seen is not None and last_seen > stale
