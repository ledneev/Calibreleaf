from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from benchpress_api.settings import Settings

# Keep in sync with docker-compose.yml.
POSTGRES_IMAGE = "postgres:18-alpine"
# Same role setup as docker-compose (ADR-0004).
INIT_DIR = Path(__file__).resolve().parents[3] / "docker" / "postgres" / "init"


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    container = PostgresContainer(
        POSTGRES_IMAGE,
        username="benchpress",
        password="benchpress",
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


def database_url(container: PostgresContainer, role: str) -> str:
    """Async URL for one of the roles created by the init script (password = role name)."""
    host = container.get_container_host_ip()
    port = container.get_exposed_port(5432)
    return f"postgresql+asyncpg://{role}:{role}@{host}:{port}/benchpress"


@pytest.fixture(scope="session")
def settings(postgres: PostgresContainer) -> Settings:
    return Settings(
        database_url=SecretStr(database_url(postgres, "benchpress_app")),
        migrations_database_url=SecretStr(database_url(postgres, "benchpress_owner")),
    )
