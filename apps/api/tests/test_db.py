from collections.abc import AsyncIterator
from typing import Annotated

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from benchpress_api.db import create_engine, get_session
from benchpress_api.main import create_app
from benchpress_api.settings import Settings


@pytest.fixture
async def app_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(settings.database_url.get_secret_value())
    yield engine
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
