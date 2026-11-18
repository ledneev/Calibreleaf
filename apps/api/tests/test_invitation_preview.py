"""Invitation preview: POST with the token in the body, no session, READ ONLY (decision R8)."""

import inspect
import typing
import uuid
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from httpx import AsyncClient
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import benchpress_api
from benchpress_api import tenancy
from benchpress_api.clock import utc_now
from benchpress_api.db import ReadOnlySession, get_read_only_session
from benchpress_api.main import create_app
from benchpress_api.models import Invitation
from benchpress_api.security.passwords import MAX_LENGTH, MIN_LENGTH
from benchpress_api.services import invitations
from benchpress_api.settings import Settings

from world import World, invite, sign_in, token_of

pytestmark = pytest.mark.anyio

PREVIEW = "/api/invitations/preview"


async def _token(client: AsyncClient, world: World, email: str = "new@example.com") -> str:
    headers = await sign_in(client, "alice@example.com")
    return token_of((await invite(client, world, headers, email))["link"])


async def test_preview_shows_organization_role_and_email_without_a_session(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    token = await _token(client, everyone)

    response = await other_client.post(PREVIEW, json={"token": token})

    assert response.status_code == 200
    assert response.json() == {
        "organization": {"id": str(everyone.org_a), "name": "A"},
        "role": "member",
        "email": "n•••@example.com",
        "password_policy": {"min_length": MIN_LENGTH, "max_length": MAX_LENGTH},
    }


async def test_preview_looks_the_same_for_a_new_and_an_existing_account(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    """R8: nothing in the answer tells whether the invited e-mail has an account (bob has)."""
    new = (await other_client.post(PREVIEW, json={"token": await _token(client, everyone)})).json()
    existing_token = await _token(client, everyone, email="bob@example.com")
    existing = (await other_client.post(PREVIEW, json={"token": existing_token})).json()

    assert existing.pop("email") == "b•••@example.com"
    assert new.pop("email") == "n•••@example.com"
    assert existing == new  # same keys, same types, same password policy


async def _set_on_all(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, **values: object
) -> None:
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
        await s.execute(update(Invitation).values(**values))


@pytest.mark.parametrize("state", ["unknown", "expired", "revoked", "accepted"])
async def test_every_invalid_token_is_the_same_404(
    everyone: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: async_sessionmaker[AsyncSession],
    state: str,
) -> None:
    token = await _token(client, everyone)
    now = utc_now()
    if state == "unknown":
        token = token[:-4] + "AAAA"
    elif state == "expired":
        await _set_on_all(app_sessions, everyone.org_a, expires_at=now - timedelta(seconds=1))
    elif state == "revoked":
        await _set_on_all(app_sessions, everyone.org_a, revoked_at=now)
    else:
        await _set_on_all(app_sessions, everyone.org_a, accepted_at=now)

    response = await other_client.post(PREVIEW, json={"token": token})

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found"}}


async def test_cross_site_preview_is_rejected(
    everyone: World, client: AsyncClient, bare_client: AsyncClient
) -> None:
    token = await _token(client, everyone)

    response = await bare_client.post(
        PREVIEW, json={"token": token}, headers={"Sec-Fetch-Site": "cross-site"}
    )

    assert response.status_code == 403


def test_preview_route_uses_the_read_only_session() -> None:
    (route,) = [
        ctx
        for ctx in iter_route_contexts(create_app(Settings(environment="dev")).routes)
        if isinstance(ctx.original_route, APIRoute) and ctx.name == "preview_invitation"
    ]
    calls = {d.call for d in cast(APIRoute, route.original_route).dependant.dependencies}
    assert get_read_only_session in calls


async def test_read_only_session_rejects_writes_on_post(app: FastAPI, client: AsyncClient) -> None:
    @app.post("/_test/read-only-post")
    async def sneaky(db: ReadOnlySession) -> str:
        try:
            await db.execute(text("insert into users (email, password_hash) values ('x@y.z', 'x')"))
        except DBAPIError as exc:
            return str(exc.orig)
        return "written"

    response = await client.post("/_test/read-only-post")

    assert "read-only transaction" in response.json()


def test_no_tenancy_function_enters_a_context_from_a_given_invitation() -> None:
    # Security review of PR #11, L3: app.org_id comes from an invitation only through
    # enter_invitation_context, which finds the row by the token hash itself. A function
    # taking an Invitation would let code pass one loaded by an id from the request.
    offenders = [
        name
        for name, function in inspect.getmembers(tenancy, inspect.iscoroutinefunction)
        if function.__module__ == tenancy.__name__
        and Invitation in typing.get_type_hints(function).values()
    ]
    assert offenders == []
    assert "enter_invitation_context" in dir(tenancy)


def test_invitation_context_is_used_only_by_the_invitation_service() -> None:
    package = Path(benchpress_api.__file__).parent
    referencing = sorted(
        path.relative_to(package).as_posix()
        for path in package.rglob("*.py")
        if "enter_invitation_context" in path.read_text(encoding="utf-8")
    )
    assert referencing == ["services/invitations.py", "tenancy.py"]


@pytest.mark.parametrize(
    ("email", "masked"),
    [
        ("ann@example.com", "a•••@example.com"),
        ("a@x.co", "a•••@x.co"),  # one letter: shown whole (accepted, ADR-0004)
        ("ёлка@пример.рф", "ё•••@пример.рф"),
        ("first.last+tag@sub.example.com", "f•••@sub.example.com"),
    ],
)
def test_masked_email(email: str, masked: str) -> None:
    assert invitations.masked_email(email) == masked
