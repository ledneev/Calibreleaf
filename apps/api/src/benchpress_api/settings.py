from datetime import timedelta
from typing import Literal, Self, cast

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder for secrets in local development; rejected when environment is "prod".
DEV_ONLY_SECRET = "dev-only-secret-do-not-use-in-production"


class Settings(BaseSettings):
    """Application settings, read from BENCHPRESS_* environment variables.

    Defaults match the local docker-compose stack and are for development only.
    """

    model_config = SettingsConfigDict(env_prefix="BENCHPRESS_")

    # "prod" enables the strict cookie (__Host- prefix, Secure); "dev" allows plain http.
    environment: Literal["dev", "prod"] = "dev"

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

    # Sessions (ADR-0004, "Сессии"): deliberately longer than OWASP's low-risk examples,
    # compensated by revocation and re-authentication for sensitive actions.
    session_idle_timeout: timedelta = timedelta(hours=12)
    session_absolute_timeout: timedelta = timedelta(days=7)
    # last_seen_at is written at most this often, not on every request.
    session_touch_interval: timedelta = timedelta(minutes=5)

    # The single origin the SPA and API are served from (ADR-0004, "Cookie и деплой").
    # The default is the Vite dev server, which proxies /api.
    allowed_origin: str = "http://localhost:5173"

    # CSRF token HMAC key. Tokens are issued with the current secret only and verified
    # against both, so a rotation keeps tokens valid until the previous one is removed.
    csrf_secret: SecretStr = SecretStr(DEV_ONLY_SECRET)
    csrf_previous_secret: SecretStr | None = None

    @model_validator(mode="after")
    def _no_dev_secrets_in_prod(self) -> Self:
        if self.environment == "prod":
            for name in ("csrf_secret",):
                value = cast(SecretStr, getattr(self, name)).get_secret_value()
                if value == DEV_ONLY_SECRET or len(value) < 32:
                    raise ValueError(f"{name} must be set to a random value of 32+ chars in prod")
        return self

    @property
    def csrf_accepted_secrets(self) -> tuple[bytes, ...]:
        current = self.csrf_secret.get_secret_value().encode()
        if self.csrf_previous_secret is None:
            return (current,)
        return (current, self.csrf_previous_secret.get_secret_value().encode())

    @property
    def session_cookie_name(self) -> str:
        # __Host- requires Secure, which a plain-http dev server cannot set.
        return "__Host-session" if self.environment == "prod" else "session"

    @property
    def session_cookie_secure(self) -> bool:
        return self.environment == "prod"
