"""Shared fixtures.

Tests talk to the database as `benchpress_app`, the role the application uses (ADR-0004).
A superuser or table owner bypasses row-level security, so isolation tests run as one
of them would pass even with broken policies. Rules:

- `app_engine` and `settings.database_url` are the only ways to get an app connection;
  `app_engine` re-checks the role on every new connection.
- the owner role is used only by Alembic (`settings.migrations_database_url`).
- the container superuser is reachable only through `superuser_database_url`, which
  exists for negative-control tests that prove RLS tests would catch a bypass.
"""

from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.postgres import PostgresContainer

from benchpress_api.db import create_engine
from benchpress_api.settings import Settings

# Keep in sync with docker-compose.yml.
POSTGRES_IMAGE = "postgres:18-alpine"
# Same role setup as docker-compose (ADR-0004).
INIT_DIR = Path(__file__).resolve().parents[3] / "docker" / "postgres" / "init"

APP_ROLE = "benchpress_app"
OWNER_ROLE = "benchpress_owner"
_SUPERUSER = "benchpress"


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
        database_url=SecretStr(_database_url(_postgres_container, APP_ROLE)),
        migrations_database_url=SecretStr(_database_url(_postgres_container, OWNER_ROLE)),
    )


@pytest.fixture(scope="session")
def superuser_database_url(_postgres_container: PostgresContainer) -> str:
    """Superuser URL. Only for negative-control tests, never for assertions about isolation."""
    return _database_url(_postgres_container, _SUPERUSER)


def _assert_app_role(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("select current_user")
        (role,) = cursor.fetchone()
    finally:
        cursor.close()
    if role != APP_ROLE:
        raise AssertionError(f"test connection runs as {role!r}, expected {APP_ROLE!r}")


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
