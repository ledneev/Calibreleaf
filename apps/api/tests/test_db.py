from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import Session

from benchpress_api.db import DbSession, create_engine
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
@pytest.mark.parametrize(
    ("granted", "problem"),
    [("benchpress_owner", "owner of relations"), ("_bypass_probe", "BYPASSRLS")],
)
async def test_app_refuses_to_start_as_member_of_a_privileged_role(
    migrated: None, settings: Settings, superuser_database_url: str, granted: str, problem: str
) -> None:
    """Membership counts: the app role could SET ROLE to the granted role (review LOW-1)."""
    superuser = create_engine(superuser_database_url)
    try:
        async with superuser.begin() as conn:
            if granted == "_bypass_probe":
                await conn.execute(text("create role _bypass_probe nologin bypassrls"))
            await conn.execute(text(f"grant {granted} to benchpress_app"))  # fixed names only
        try:
            with pytest.raises(RuntimeError, match=problem):
                await _start_app(settings)
        finally:
            async with superuser.begin() as conn:
                await conn.execute(text(f"revoke {granted} from benchpress_app"))
                if granted == "_bypass_probe":
                    await conn.execute(text("drop role _bypass_probe"))
    finally:
        await superuser.dispose()
    await _start_app(settings)  # and starts again once the grant is gone


@pytest.mark.anyio
async def test_db_session_dependency_yields_working_session(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/_test/db")
    async def probe(session: DbSession) -> int:
        return (await session.execute(text("select 1"))).scalar_one()

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/_test/db")

    assert response.status_code == 200
    assert response.json() == 1


@pytest.mark.anyio
async def test_failed_commit_is_not_reported_as_success(settings: Settings) -> None:
    app = create_app(settings)

    def fail_commit(_session: Session) -> None:
        raise RuntimeError("commit failed")

    @app.post("/_test/commit")
    async def handler(session: DbSession) -> str:
        event.listen(session.sync_session, "before_commit", fail_commit)
        return "ok"

    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/_test/commit", headers={"Sec-Fetch-Site": "same-origin"})

    # With the default request scope the commit would run after "ok" was sent.
    assert response.status_code == 500


@pytest.mark.anyio
async def test_errors_do_not_include_bound_parameters(settings: Settings) -> None:
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        with pytest.raises(DBAPIError) as exc:
            async with engine.connect() as conn:
                await conn.execute(text("select cast(:v as text), 1 / 0"), {"v": "secret-value"})
    finally:
        await engine.dispose()

    assert "division by zero" in str(exc.value)
    assert "secret-value" not in str(exc.value)
