"""Versioned, exact USD prices. A snapshot never controls model activation."""

import re
from datetime import date
from decimal import ROUND_CEILING, Context, Decimal, localcontext
from importlib.resources import files
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from benchpress_api.providers.base import Usage

USD_QUANTUM = Decimal("0.000000000001")
PRICE_MAX = Decimal("0.001")
AMOUNT_LIMIT = Decimal("1000000000000")
PRICE_TEXT = re.compile(r"[0-9]{1,14}(?:\.[0-9]{1,12})?(?:[eE][+-]?[0-9]{1,2})?")
Positive = Annotated[StrictInt, Field(gt=0, le=2**31 - 1)]
Overhead = Annotated[StrictInt, Field(ge=0, le=2**31 - 1)]


class Prices(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input_usd_per_token: Decimal | None
    output_usd_per_token: Decimal | None
    cached_input_usd_per_token: Decimal | None = None

    @field_validator("*", mode="before")
    @classmethod
    def decimal_string(cls, value: object) -> Decimal | None:
        if value is None:
            return None
        if not isinstance(value, str) or not PRICE_TEXT.fullmatch(value):
            raise ValueError("prices must be nonnegative decimal strings")
        price = Decimal(value)
        scale = price.as_tuple().exponent
        if not isinstance(scale, int) or scale < -12 or price > PRICE_MAX:
            raise ValueError("price exceeds the USD range or scale")
        return price

    @model_validator(mode="after")
    def check_rates(self) -> Self:
        if (self.input_usd_per_token is None) != (self.output_usd_per_token is None):
            raise ValueError("input and output price must both be present or both absent")
        if self.cached_input_usd_per_token is not None and (
            self.input_usd_per_token is None
            or self.cached_input_usd_per_token > self.input_usd_per_token
        ):
            raise ValueError("cached price cannot exceed input price")
        return self

    def usage_cost(self, usage: Usage) -> Decimal | None:
        input_count, output_count = usage.input_tokens, usage.output_tokens
        cached = usage.cached_input_tokens if usage.cached_input_tokens is not None else 0
        counts = (input_count, output_count, cached)
        if any(type(n) is not int or n < 0 for n in counts) or cached > input_count:
            raise ValueError("invalid token counts")
        if self.input_usd_per_token is None or self.output_usd_per_token is None:
            return None
        if max(counts) >= 10 ** (24 + 1):
            raise ValueError("token count out of range")
        discounted = self.cached_input_usd_per_token
        if discounted is None:
            cached = 0
        # 25 token digits plus at most 12 significant price digits and space for addition.
        with localcontext(Context(prec=50)):
            amount = (
                (input_count - cached) * self.input_usd_per_token
                + cached * (discounted if discounted is not None else Decimal(0))
                + output_count * self.output_usd_per_token
            )
        if amount >= AMOUNT_LIMIT:
            raise ValueError("cost exceeds NUMERIC(24,12)")
        return amount

    def upper_cost(self, input_tokens: int, max_output_tokens: int) -> Decimal | None:
        cost = self.usage_cost(Usage(input_tokens, max_output_tokens))
        if cost is None:
            return None
        with localcontext(Context(prec=50)):
            return cost.quantize(USD_QUANTUM, rounding=ROUND_CEILING)


class ModelPrice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Literal["groq"]
    model: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,199}$")]
    prices: Prices
    verified_at: date
    source_url: Annotated[str, Field(pattern=r"^https://[^\s]+$", max_length=512)]
    active: Literal[True, False]
    context_window: Positive
    max_completion_tokens: Positive
    output_modalities: tuple[Literal["text", "speech", "audio", "image"], ...]
    reasoning: Literal[True, False]
    # Status-specific Free-tier evidence belongs to the reviewed catalog entry.
    confirmed_free_refusals: tuple[Annotated[StrictInt, Field(ge=400, le=599)], ...] = ()
    rpm: Positive | None = None
    rpd: Positive | None = None
    tpm: Positive | None = None
    tpd: Positive | None = None
    limiter_overhead_tokens: Overhead | None = None
    budget_overhead_tokens: Overhead | None = None


class PriceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Positive
    models: tuple[ModelPrice, ...]

    @model_validator(mode="after")
    def unique_models(self) -> Self:
        if len({(entry.provider, entry.model) for entry in self.models}) != len(self.models):
            raise ValueError("duplicate model")
        return self


def load_price_snapshot() -> PriceSnapshot:
    data = files("benchpress_api.providers").joinpath("prices.json").read_bytes()
    return PriceSnapshot.model_validate_json(data)


def groq_prices(raw: dict[str, str] | None) -> Prices:
    return Prices.model_validate(
        {
            "input_usd_per_token": raw["prompt"] if raw else None,
            "output_usd_per_token": raw["completion"] if raw else None,
            "cached_input_usd_per_token": raw.get("input_cache_read") if raw else None,
        }
    )
