"""Shared fixtures.

Tests talk to the database as `benchpress_app`, the role the application uses (ADR-0004).
A superuser or table owner bypasses row-level security, so isolation tests run as one
of them would pass even with broken policies. Rules:

- `app_engine` and `settings.database_url` are the only ways to get an app connection;
  `app_engine` re-checks the role on every new connection. `worker_engine` is the same
  for the worker role (ADR-0003).
- the owner role is used only by Alembic (`alembic_config`) and by `clean_db`, which
  truncates tables between tests and never reads data or asserts anything.
- the container superuser is reachable only through `superuser_database_url`, which
  exists for negative-control tests that prove RLS tests would catch a bypass.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, cast

import httpx2
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from benchpress_api.db import create_engine, create_session_factory
from benchpress_api.main import create_app
from benchpress_api.security.passwords import PasswordHasher, VerifyResult
from benchpress_api.settings import Settings

from world import PASSWORD, ClientFactory, World, seed_world, set_password_hash

# Keep in sync with docker-compose.yml.
POSTGRES_IMAGE = "postgres:18-alpine"
# Same role setup as docker-compose (ADR-0004).
INIT_DIR = Path(__file__).resolve().parents[3] / "docker" / "postgres" / "init"
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"

APP_ROLE = "benchpress_app"
OWNER_ROLE = "benchpress_owner"
WORKER_ROLE = "benchpress_worker"
_SUPERUSER = "benchpress"


@pytest.fixture(autouse=True)
def offline_provider_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    real = httpx2.AsyncHTTPTransport.handle_async_request

    async def local_only(
        transport: httpx2.AsyncHTTPTransport, request: httpx2.Request
    ) -> httpx2.Response:
        if request.url.host not in ("localhost", "127.0.0.1", "::1"):
            pytest.fail("External provider HTTP is disabled during tests")
        return await real(transport, request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", local_only)


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def _postgres_container() -> Iterator[PostgresContainer]:
    container = PostgresContainer(
        POSTGRES_IMAGE,
        username=_SUPERUSER,
        password=_SUPERUSER,
        dbname="benchpress",
        driver=None,
    ).with_volume_mapping(str(INIT_DIR), "/docker-entrypoint-initdb.d", "ro")
    try:
        container.start()
    except Exception as exc:
        pytest.fail(f"Could not start Postgres via Testcontainers, is Docker running? {exc}")
    try:
        yield container
    finally:
        container.stop()


def _database_url(container: PostgresContainer, role: str) -> str:
    """Async URL for a role of the test cluster (password = role name)."""
    host = container.get_container_host_ip()
    port = container.get_exposed_port(5432)
    return f"postgresql+asyncpg://{role}:{role}@{host}:{port}/benchpress"


@pytest.fixture(scope="session")
def settings(_postgres_container: PostgresContainer) -> Settings:
    return Settings(
        environment="dev",
        database_url=SecretStr(_database_url(_postgres_container, APP_ROLE)),
        migrations_database_url=SecretStr(_database_url(_postgres_container, OWNER_ROLE)),
    )


@pytest.fixture(scope="session")
def worker_database_url(_postgres_container: PostgresContainer) -> str:
    """URL of the worker role, which has only the rights its migrations grant."""
    return _database_url(_postgres_container, WORKER_ROLE)


@pytest.fixture(scope="session")
def superuser_database_url(_postgres_container: PostgresContainer) -> str:
    """Superuser URL. Only for negative-control tests, never for assertions about isolation."""
    return _database_url(_postgres_container, _SUPERUSER)


def _role_guard(expected: str) -> Callable[[Any, Any], None]:
    def check(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("select current_user")
            (role,) = cursor.fetchone()
        finally:
            cursor.close()
        if role != expected:
            raise AssertionError(f"test connection runs as {role!r}, expected {expected!r}")

    return check


_assert_app_role = _role_guard(APP_ROLE)


@pytest.fixture
def app_role_guard() -> Callable[[Any, Any], None]:
    """The connect-event listener used by `app_engine`, exposed so its own test can use it."""
    return _assert_app_role


@pytest.fixture
async def app_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(settings.database_url.get_secret_value())
    event.listen(engine.sync_engine, "connect", _assert_app_role)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def worker_engine(worker_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(worker_database_url)
    event.listen(engine.sync_engine, "connect", _role_guard(WORKER_ROLE))
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def app_sessions(app_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(app_engine)


@pytest.fixture
def alembic_config(settings: Settings) -> Config:
    config = Config(ALEMBIC_INI)
    config.attributes["database_url"] = settings.migrations_database_url.get_secret_value()
    return config


# Sync on purpose: migrations/env.py calls asyncio.run(), which cannot run inside the
# event loop of an async test or fixture.
@pytest.fixture(scope="session")
def migrated(settings: Settings) -> None:
    config = Config(ALEMBIC_INI)
    config.attributes["database_url"] = settings.migrations_database_url.get_secret_value()
    command.upgrade(config, "head")


@pytest.fixture
async def clean_db(migrated: None, settings: Settings) -> AsyncIterator[None]:
    """Schema at head and every table empty. Truncation needs the owner role: the app
    role has no TRUNCATE and, under RLS, could not see other tenants' rows to delete."""
    engine = create_engine(settings.migrations_database_url.get_secret_value())
    try:
        async with engine.begin() as conn:
            tables = (
                await conn.scalars(
                    text(
                        "select quote_ident(tablename) from pg_tables"
                        " where schemaname = 'public' and tablename <> 'alembic_version'"
                    )
                )
            ).all()
            if tables:
                # Identifiers come from the catalog, quoted by quote_ident.
                await conn.execute(text(f"truncate {', '.join(tables)} cascade"))
    finally:
        await engine.dispose()
    yield


@pytest.fixture
async def world(clean_db: None, app_sessions: async_sessionmaker[AsyncSession]) -> World:
    return await seed_world(app_sessions)


@pytest.fixture
async def app(clean_db: None, settings: Settings) -> AsyncIterator[FastAPI]:
    """The application with its lifespan running (role check, dummy hash, engine)."""
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Behaves like the SPA's browser: every request is marked same-origin."""
    transport = ASGITransport(app=app)
    headers = {"Sec-Fetch-Site": "same-origin"}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as http:
        yield http


def _hasher(application: FastAPI) -> PasswordHasher:
    return cast(PasswordHasher, application.state.password_hasher)


@pytest.fixture
async def alice(
    app: FastAPI, world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> World:
    """The world, with alice's real password set to PASSWORD."""
    await set_password_hash(app_sessions, world.alice, await _hasher(app).hash(PASSWORD))
    return world


@pytest.fixture
def verify_calls(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Records the stored hash of every password verification, real or dummy."""
    hasher = _hasher(app)
    original: Callable[[str, str], Awaitable[VerifyResult]] = hasher.verify
    calls: list[str] = []

    async def spy(stored_hash: str, password: str) -> VerifyResult:
        calls.append(stored_hash)
        return await original(stored_hash, password)

    monkeypatch.setattr(hasher, "verify", spy)
    return calls


@pytest.fixture
async def make_client(alice: World, settings: Settings) -> AsyncIterator[ClientFactory]:
    """A client for an app built with setting overrides, connecting from `client_ip`."""
    async with AsyncExitStack() as stack:

        async def make(client_ip: str = "203.0.113.7", **overrides: Any) -> AsyncClient:
            application = create_app(settings.model_copy(update=overrides))
            await stack.enter_async_context(application.router.lifespan_context(application))
            transport = ASGITransport(app=application, client=(client_ip, 40000))
            return await stack.enter_async_context(
                AsyncClient(
                    transport=transport,
                    base_url="http://test",
                    headers={"Sec-Fetch-Site": "same-origin"},
                )
            )

        yield make


@pytest.fixture
async def other_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """A second browser: its own cookie jar, same app."""
    transport = ASGITransport(app=app)
    headers = {"Sec-Fetch-Site": "same-origin"}
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers) as http:
        yield http


@pytest.fixture
async def bare_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """No Fetch Metadata or Origin headers unless a test adds them (CSRF tests)."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


@pytest.fixture
async def everyone(
    app: FastAPI, world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> World:
    """The world, with PASSWORD set for alice, bob and carol."""
    password_hash = await _hasher(app).hash(PASSWORD)
    for user in (world.alice, world.bob, world.carol):
        await set_password_hash(app_sessions, user, password_hash)
    return world
