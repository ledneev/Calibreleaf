"""The models an experiment may run (ADR-0008, sections 1 and 8a).

Stage 2 PR-2a knows one: the fake provider, for development and tests only. Real providers
and their price table come later; the list is in code, never from the user or the database.
"""

from dataclasses import dataclass
from typing import Literal

from benchpress_api.run_settings import RunSettings


@dataclass(frozen=True, slots=True)
class ModelSpec:
    provider: str
    model: str
    # The model's own output limit; None means only max_output_tokens_cap applies.
    max_output_tokens: int | None


FAKE = ModelSpec(provider="fake", model="fake", max_output_tokens=None)


def available_models(environment: Literal["dev", "prod"]) -> list[ModelSpec]:
    """The fake model exists only in development: production answers with none."""
    return [FAKE] if environment == "dev" else []


def find(environment: Literal["dev", "prod"], provider: str, model: str) -> ModelSpec | None:
    for spec in available_models(environment):
        if (spec.provider, spec.model) == (provider, model):
            return spec
    return None


def output_limit(spec: ModelSpec, run_settings: RunSettings) -> int:
    """The highest max_output_tokens a cell of this model may ask for."""
    cap = run_settings.max_output_tokens_cap
    return cap if spec.max_output_tokens is None else min(cap, spec.max_output_tokens)
