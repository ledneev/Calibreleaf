from datetime import timedelta
from typing import Literal, Self, cast

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder for secrets in local development; rejected when environment is "prod".
DEV_ONLY_SECRET = "dev-only-secret-do-not-use-in-production"


class Settings(BaseSettings):
    """Application settings, read from BENCHPRESS_* environment variables.

    Defaults match the local docker-compose stack and are for development only.
    """

    model_config = SettingsConfigDict(env_prefix="BENCHPRESS_")

    # Required, no default (security review of PR #6, MEDIUM-1): a deployment that forgot
    # it must not start with dev secrets and a plain-http cookie. "prod" enables the strict
    # cookie (__Host- prefix, Secure) and rejects dev secrets; "dev" allows plain http.
    environment: Literal["dev", "prod"]

    # Application connection: benchpress_app role, subject to row-level security.
    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://benchpress_app:benchpress_app@127.0.0.1:5432/benchpress"
    )
    # Migrations connection: benchpress_owner role, owns the schema.
    migrations_database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://benchpress_owner:benchpress_owner@127.0.0.1:5432/benchpress"
    )

    # Connection pool of the app role. A request holds at most one pooled connection at a
    # time (auxiliary short transactions never overlap the request transaction), so the
    # pool bounds concurrent DB work, not concurrent requests.
    database_pool_size: int = Field(default=10, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    database_pool_timeout: float = Field(default=10.0, gt=0)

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
    # Sensitive actions need a password entered in this session within this window.
    reauthentication_window: timedelta = timedelta(minutes=15)
    # Invitations (ADR-0004, "Регистрация: только по приглашениям"): single use, this long.
    invitation_ttl: timedelta = timedelta(hours=72)
    # Wrong e-mails one link may be tried with on the new-account path; the last one revokes
    # it, so the invited e-mail cannot be guessed through the link (ADR-0004).
    invitation_max_email_mismatches: int = Field(default=5, ge=1)

    # Dataset upload limits (ADR-0005). The body size is checked before parsing.
    dataset_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1)
    dataset_max_rows: int = Field(default=10_000, ge=1)
    dataset_max_columns: int = Field(default=100, ge=1)
    dataset_max_value_chars: int = Field(default=65_536, ge=1)
    # Uploads read and parsed at once per process; bounds memory and the pooled
    # connections held while bodies arrive. Others get 503 uploads_busy. Measured worst
    # case ~306 MB per upload at the 10 MB limit: see ADR-0005 before raising it.
    dataset_max_concurrent_uploads: int = Field(default=2, ge=1)
    # Per organization; None means max(1, dataset_max_concurrent_uploads - 1), so one
    # tenant never holds every slot of a process (and a single slot still allows one).
    dataset_max_concurrent_uploads_per_org: int | None = Field(default=None, ge=1)
    # The whole body must arrive within this time, or 408 body_timeout: a trickled body
    # must not hold an upload slot indefinitely. 10 MB in 60 s is about 170 KB/s.
    dataset_body_timeout: float = Field(default=60.0, gt=0)

    # The single origin the SPA and API are served from (ADR-0004, "Cookie и деплой").
    # The default is the Vite dev server, which proxies /api.
    allowed_origin: str = "http://localhost:5173"

    # CSRF token HMAC key. Tokens are issued with the current secret only and verified
    # against both, so a rotation keeps tokens valid until the previous one is removed.
    csrf_secret: SecretStr = SecretStr(DEV_ONLY_SECRET)
    csrf_previous_secret: SecretStr | None = None

    # Login rate limit (ADR-0004, "Защита входа"). Counters are keyed by an HMAC of the
    # e-mail / IP with this secret, so neither is stored.
    rate_limit_key_secret: SecretStr = SecretStr(DEV_ONLY_SECRET)
    login_account_free_failures: int = Field(default=5, ge=1)
    login_account_window: timedelta = timedelta(hours=24)
    login_ip_free_failures: int = Field(default=50, ge=1)
    login_ip_window: timedelta = timedelta(hours=1)
    login_max_delay: timedelta = timedelta(minutes=15)

    # Reverse proxies whose X-Forwarded-For is trusted (ADR-0004, "IP клиента за reverse
    # proxy"). Applied by the app itself; `benchpress serve` keeps uvicorn's handling off.
    forwarded_allow_ips: list[str] = Field(default_factory=lambda: ["127.0.0.1", "::1"])

    @property
    def dataset_uploads_per_org(self) -> int:
        if self.dataset_max_concurrent_uploads_per_org is not None:
            return self.dataset_max_concurrent_uploads_per_org
        return max(1, self.dataset_max_concurrent_uploads - 1)

    @field_validator("forwarded_allow_ips")
    @classmethod
    def _no_wildcard_proxy(cls, value: list[str]) -> list[str]:
        if "*" in value:
            # With '*' uvicorn takes the leftmost X-Forwarded-For entry, which any client forges.
            raise ValueError("'*' is not allowed: list the reverse proxy addresses")
        return value

    @model_validator(mode="after")
    def _no_tenant_takes_every_upload_slot(self) -> Self:
        # Fourth security review of PR #12, L3: a per-org limit at or above the process
        # slots lets one tenant (an admin with extra accounts) hold all of them again.
        per_org = self.dataset_max_concurrent_uploads_per_org
        slots = self.dataset_max_concurrent_uploads
        if per_org is not None and slots > 1 and per_org >= slots:
            raise ValueError(
                "dataset_max_concurrent_uploads_per_org must be below "
                "dataset_max_concurrent_uploads (per_org < slots)"
            )
        return self

    @model_validator(mode="after")
    def _no_dev_secrets_in_prod(self) -> Self:
        if self.environment == "prod":
            for name in ("csrf_secret", "csrf_previous_secret", "rate_limit_key_secret"):
                secret = cast(SecretStr | None, getattr(self, name))
                if secret is None:  # only csrf_previous_secret is optional
                    continue
                value = secret.get_secret_value()
                if value == DEV_ONLY_SECRET or len(value) < 32:
                    raise ValueError(f"{name} must be set to a random value of 32+ chars in prod")
            if not self.allowed_origin.startswith("https://"):
                # Also catches the dev default left in place.
                raise ValueError("allowed_origin must be the https:// origin of the SPA in prod")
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


def load_settings() -> Settings:
    """Settings from BENCHPRESS_* environment variables; fails if BENCHPRESS_ENVIRONMENT
    is not set. The checker cannot see that required fields come from the environment."""
    return Settings()  # pyright: ignore[reportCallIssue]


class MigrationSettings(BaseSettings):
    """What Alembic needs: only the owner-role URL, so migrations do not depend on the
    application's environment and secrets."""

    model_config = SettingsConfigDict(env_prefix="BENCHPRESS_", extra="ignore")

    migrations_database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://benchpress_owner:benchpress_owner@127.0.0.1:5432/benchpress"
    )
