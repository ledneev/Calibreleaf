from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from benchpress_api.db import create_engine, get_session
from benchpress_api.main import create_app
from benchpress_api.settings import Settings


@pytest.fixture
async def owner_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(settings.migrations_database_url.get_secret_value())
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_app_connects_as_role_subject_to_rls(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select current_user, rolsuper, rolbypassrls"
                    " from pg_roles where rolname = current_user"
                )
            )
        ).one()

    assert tuple(row) == ("benchpress_app", False, False)


@pytest.mark.anyio
async def test_test_engine_guard_rejects_other_roles(
    settings: Settings, app_role_guard: Callable[[Any, Any], None]
) -> None:
    engine = create_engine(settings.migrations_database_url.get_secret_value())
    event.listen(engine.sync_engine, "connect", app_role_guard)
    try:
        with pytest.raises(AssertionError, match="benchpress_owner"):
            async with engine.connect():
                pass
    finally:
        await engine.dispose()


async def _start_app(settings: Settings) -> None:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        pass


@pytest.mark.anyio
async def test_app_refuses_to_start_as_superuser(
    settings: Settings, superuser_database_url: str
) -> None:
    bad = settings.model_copy(update={"database_url": SecretStr(superuser_database_url)})

    with pytest.raises(RuntimeError, match="superuser, BYPASSRLS"):
        await _start_app(bad)


@pytest.mark.anyio
async def test_app_refuses_to_start_as_table_owner(
    settings: Settings, owner_engine: AsyncEngine
) -> None:
    bad = settings.model_copy(update={"database_url": settings.migrations_database_url})
    async with owner_engine.begin() as conn:
        await conn.execute(text("create table public._role_check_probe (id int)"))
    try:
        with pytest.raises(RuntimeError, match="owner of relations"):
            await _start_app(bad)
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(text("drop table public._role_check_probe"))


@pytest.mark.anyio
async def test_get_session_dependency_yields_working_session(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/_test/db")
    async def probe(session: Annotated[AsyncSession, Depends(get_session)]) -> int:
        return (await session.execute(text("select 1"))).scalar_one()

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/_test/db")

    assert response.status_code == 200
    assert response.json() == 1
