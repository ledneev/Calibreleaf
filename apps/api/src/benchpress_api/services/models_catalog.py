"""Locally reviewed model metadata and deployment admission gates."""

from dataclasses import dataclass
from typing import Literal

from benchpress_api.run_settings import RunSettings
from benchpress_api.services.pricing import ModelPrice
from benchpress_api.services.pricing import load_price_snapshot as load_price_snapshot


@dataclass(frozen=True, slots=True)
class ModelSpec:
    provider: str
    model: str
    # The model's own output limit; None means only max_output_tokens_cap applies.
    max_output_tokens: int | None
    price: ModelPrice | None = None
    version: int = 0


FAKE = ModelSpec(provider="fake", model="fake", max_output_tokens=None)


def available_models(
    environment: Literal["dev", "prod"], settings: RunSettings | None = None
) -> list[ModelSpec]:
    """The fake model exists only in development: production answers with none."""
    models = [FAKE] if environment == "dev" else []
    if settings and settings.groq_launch_enabled and settings.groq_free_revisions:
        snapshot = load_price_snapshot()
        models.extend(
            ModelSpec("groq", entry.model, entry.max_completion_tokens, entry, snapshot.version)
            for entry in snapshot.models
            if entry.active
            and "text" in entry.output_modalities
            and entry.prices.input_usd_per_token is not None
            and entry.rpm
            and entry.tpm
            and entry.rpd
        )
    return models


def find(
    environment: Literal["dev", "prod"],
    provider: str,
    model: str,
    settings: RunSettings | None = None,
) -> ModelSpec | None:
    for spec in available_models(environment, settings):
        if (spec.provider, spec.model) == (provider, model):
            return spec
    return None


def output_limit(spec: ModelSpec, run_settings: RunSettings) -> int:
    """The highest max_output_tokens a cell of this model may ask for."""
    cap = run_settings.max_output_tokens_cap
    return cap if spec.max_output_tokens is None else min(cap, spec.max_output_tokens)
