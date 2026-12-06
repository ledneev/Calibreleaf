from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from benchpress_api.settings import DEV_ONLY_SECRET

WORKER_ROLE = "benchpress_worker"


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BENCHPRESS_", hide_input_in_errors=True)

    environment: Literal["dev", "prod"]
    worker_database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://benchpress_worker:benchpress_worker@127.0.0.1:5432/benchpress"
    )

    @model_validator(mode="after")
    def validate_database_url(self) -> Self:
        try:
            url = make_url(self.worker_database_url.get_secret_value())
        except (ArgumentError, ValueError):
            raise ValueError("Invalid worker database URL") from None
        if url.drivername != "postgresql+asyncpg" or url.username != WORKER_ROLE:
            raise ValueError("Use a PostgreSQL asyncpg URL for benchpress_worker")
        if "user" in url.query or "password" in url.query:
            raise ValueError("Put worker credentials in the URL authority")
        if self.environment == "prod" and url.password in (None, "", WORKER_ROLE, DEV_ONLY_SECRET):
            raise ValueError("Set a production worker database password")
        return self


def load_worker_settings() -> WorkerSettings:
    return WorkerSettings()  # pyright: ignore[reportCallIssue]
