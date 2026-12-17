"""Every platform value of an experiment run, in one place (ADR-0008 section 14).

Read from BENCHPRESS_RUN_* environment variables, defined once and used by the API and the
worker. Fields appear here as the code that reads them is written: a value nobody reads
is not a setting yet. Per-model values (prices, limits of a model) live in the price
table, not here.
"""

import uuid
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class RunSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BENCHPRESS_RUN_")

    # [chosen] Upper bound of max_output_tokens of a cell (ADR-0008 section 2); a model's
    # own limit can only lower it.
    max_output_tokens_cap: int = Field(default=16_384, ge=1)
    # [chosen] Size of a prompt's system text and of its user template, each, in UTF-8
    # bytes as sent (not normalized, not trimmed: whitespace in a prompt is content).
    prompt_text_max_bytes: int = Field(default=65_536, ge=1)
    stored_output_max_bytes: int = Field(default=16_384, ge=1)

    max_checks_per_experiment: int = Field(default=4, ge=0, le=4)
    json_check_max_bytes: int = Field(default=65_536, ge=1, le=65_536)
    schema_max_bytes: int = Field(default=16_384, ge=1, le=16_384)
    schema_max_depth: int = Field(default=10, ge=1, le=10)

    groq_launch_enabled: bool = False
    groq_free_revisions: frozenset[tuple[uuid.UUID, uuid.UUID, int]] = frozenset()
    max_cells_per_experiment: int = Field(default=12, ge=1, le=12)
    max_calls_per_experiment: int = Field(default=20_000, ge=1, le=20_000)
    budget_overhead_tokens_default: int = Field(default=512, ge=0, le=2**31 - 1)
    limiter_overhead_tokens_default: int = Field(default=128, ge=0, le=2**31 - 1)
    org_storage_quota_bytes: int = Field(default=524_288_000, ge=1)
    rendered_prompt_max_bytes: int = Field(default=1_048_576, ge=1, le=2**30)

    worker_concurrency: int = Field(default=4, ge=1)
    max_running_per_org: int = Field(default=2, ge=1)
    job_lease_seconds: float = Field(default=90, gt=0, allow_inf_nan=False)
    job_heartbeat_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    job_poison_after_lease_expiries: int = Field(default=2, ge=1)
    job_cleanup_batch_size: int = Field(default=1000, ge=1)
    job_poll_seconds: float = Field(default=0.25, gt=0, allow_inf_nan=False)
    worker_shutdown_grace_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    fake_delay_seconds: float = Field(default=0, ge=0, allow_inf_nan=False)
    fake_call_timeout_seconds: float = Field(default=80, gt=0, allow_inf_nan=False)
    http_connect_timeout_s: float = Field(default=5, gt=0, allow_inf_nan=False)
    http_read_timeout_s: float = Field(default=60, gt=0, allow_inf_nan=False)
    http_write_timeout_s: float = Field(default=10, gt=0, allow_inf_nan=False)
    http_pool_timeout_s: float = Field(default=5, gt=0, allow_inf_nan=False)
    call_deadline_margin_s: float = Field(default=5, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_lease(self) -> Self:
        if self.job_lease_seconds < 3 * self.job_heartbeat_seconds:
            raise ValueError("job_lease_seconds must cover at least three heartbeats")
        return self


def load_run_settings() -> RunSettings:
    return RunSettings()
