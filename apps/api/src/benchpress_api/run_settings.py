"""Every platform value of an experiment run, in one place (ADR-0008 section 14).

Read from BENCHPRESS_RUN_* environment variables, defined once and used by the API and the
worker. Fields appear here as the code that reads them is written: a value nobody reads
is not a setting yet. Per-model values (prices, limits of a model) live in the price
table, not here.
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RunSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BENCHPRESS_RUN_")

    # [chosen] Upper bound of max_output_tokens of a cell (ADR-0008 section 2); a model's
    # own limit can only lower it.
    max_output_tokens_cap: int = Field(default=16_384, ge=1)
    # [chosen] Size of a prompt's system text and of its user template, each, in UTF-8
    # bytes as sent (not normalized, not trimmed: whitespace in a prompt is content).
    prompt_text_max_bytes: int = Field(default=65_536, ge=1)


def load_run_settings() -> RunSettings:
    return RunSettings()
