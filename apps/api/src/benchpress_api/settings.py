from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, read from BENCHPRESS_* environment variables.

    Defaults match the local docker-compose stack and are for development only.
    """

    model_config = SettingsConfigDict(env_prefix="BENCHPRESS_")

    # Application connection: benchpress_app role, subject to row-level security.
    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://benchpress_app:benchpress_app@127.0.0.1:5432/benchpress"
    )
    # Migrations connection: benchpress_owner role, owns the schema.
    migrations_database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://benchpress_owner:benchpress_owner@127.0.0.1:5432/benchpress"
    )
