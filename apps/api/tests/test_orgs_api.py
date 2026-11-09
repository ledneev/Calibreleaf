"""Tenant isolation at the API level (ADR-0004): membership is checked before any logic."""

import uuid
from typing import cast

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.db import DbSession
from benchpress_api.org_access import AdminContext
from benchpress_api.security.passwords import PasswordHasher

from world import PASSWORD, World, set_password_hash, sign_in

pytestmark = pytest.mark.anyio


@pytest.fixture
async def everyone(
    app: FastAPI, world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> World:
    password_hash = await cast(PasswordHasher, app.state.password_hasher).hash(PASSWORD)
    for user in (world.alice, world.bob, world.carol):
        await set_password_hash(app_sessions, user, password_hash)
    return world


async def test_my_organizations(
    everyone: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    await sign_in(client, "alice@example.com")
    await sign_in(other_client, "carol@example.com")

    alice_orgs = (await client.get("/api/orgs")).json()
    carol_orgs = (await other_client.get("/api/orgs")).json()

    assert alice_orgs == [{"id": str(everyone.org_a), "name": "A", "role": "owner"}]
    assert [(o["name"], o["role"]) for o in carol_orgs] == [("A", "member"), ("B", "member")]


async def test_non_members_get_the_same_404_as_for_a_missing_org(
    everyone: World, client: AsyncClient
) -> None:
    await sign_in(client, "alice@example.com")

    own = await client.get(f"/api/orgs/{everyone.org_a}")
    foreign = await client.get(f"/api/orgs/{everyone.org_b}")
    missing = await client.get(f"/api/orgs/{uuid.uuid4()}")

    assert own.status_code == 200
    assert own.json() == {"id": str(everyone.org_a), "name": "A", "role": "owner"}
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == {"error": {"code": "not_found"}}


async def test_org_routes_need_a_session(everyone: World, client: AsyncClient) -> None:
    assert (await client.get("/api/orgs")).status_code == 401
    assert (await client.get(f"/api/orgs/{everyone.org_a}")).status_code == 401


@pytest.fixture
def admin_probe(app: FastAPI) -> FastAPI:
    @app.get("/api/orgs/{org_id}/_test/admin")
    async def admin_only(ctx: AdminContext, db: DbSession) -> str | None:
        # The org context the RLS policies see in this request.
        return await db.scalar(text("select current_setting('app.org_id', true)"))

    return app


async def test_role_requirement_and_org_context(
    everyone: World, admin_probe: FastAPI, client: AsyncClient, other_client: AsyncClient
) -> None:
    await sign_in(client, "alice@example.com")  # owner of A
    await sign_in(other_client, "carol@example.com")  # member of A

    owner = await client.get(f"/api/orgs/{everyone.org_a}/_test/admin")
    member = await other_client.get(f"/api/orgs/{everyone.org_a}/_test/admin")
    outsider = await client.get(f"/api/orgs/{everyone.org_b}/_test/admin")

    assert owner.status_code == 200 and owner.json() == str(everyone.org_a)
    assert member.status_code == 403 and member.json() == {"error": {"code": "forbidden"}}
    assert outsider.status_code == 404
