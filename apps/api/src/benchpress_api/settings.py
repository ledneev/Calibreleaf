from pydantic import Field, SecretStr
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

    # Password hashing (ADR-0004, "Пароли"). Pinned here, not taken from argon2-cffi
    # defaults, so a library upgrade cannot change them silently. argon2id, RFC 9106
    # LOW_MEMORY profile; memory cost is in KiB.
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_cost: int = Field(default=65536, ge=8)
    argon2_parallelism: int = Field(default=4, ge=1)
    argon2_hash_len: int = Field(default=32, ge=16)
    argon2_salt_len: int = Field(default=16, ge=16)
    # Each hash takes argon2_memory_cost; concurrency bounds memory use, the queue bounds
    # waiting requests. Tune both to the server's CPU and memory.
    hash_concurrency: int = Field(default=4, ge=1)
    hash_queue_limit: int = Field(default=32, ge=0)
    hash_queue_timeout: float = Field(default=2.0, gt=0)
