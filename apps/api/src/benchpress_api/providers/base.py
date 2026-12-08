"""Completion results independent of the provider's HTTP response."""

from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import SecretStr

from benchpress_api.models.provider_key import KeyErrorCode

FinishReason = Literal["stop", "length", "content_filter", "tool_calls", "function_call", "unknown"]


@dataclass(frozen=True, slots=True)
class KeyCheck:
    outcome: Literal["valid", "unverified", "rejected", "unexpected_redirect", "failed", "busy"]
    error: KeyErrorCode | None = None


class ProviderKeyChecker(Protocol):
    async def check_key(self, key: SecretStr) -> KeyCheck: ...


@dataclass(frozen=True, slots=True)
class CompletionRequest:
    model: str
    system: str = field(repr=False)
    user: str = field(repr=False)
    max_output_tokens: int
    temperature: float = 0


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ProviderTimings:
    queue_seconds: float | None = None
    prompt_seconds: float | None = None
    completion_seconds: float | None = None
    total_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class RateLimits:
    retry_after_seconds: int | None = None
    remaining_requests: int | None = None
    remaining_tokens: int | None = None
    reset_requests: str | None = None
    reset_tokens: str | None = None


@dataclass(frozen=True, slots=True)
class CompletionResult:
    text: str = field(repr=False)
    finish_reason: FinishReason
    usage: Usage
    latency_ms: int
    request_id: str | None = None
    timings: ProviderTimings = field(default_factory=ProviderTimings)
    rate_limits: RateLimits = field(default_factory=RateLimits)
    output_truncated: bool = False

    @property
    def output_empty_truncated(self) -> bool:
        return self.finish_reason == "length" and not self.text and not self.output_truncated


@dataclass(frozen=True, slots=True)
class ProviderFailure:
    """A transport or provider outcome. Billing and retry policy belong to the caller."""

    code: Literal[
        "invalid_request",
        "provider_unreachable",
        "outcome_unknown",
        "rate_limited",
        "request_refused_by_provider",
        "provider_unavailable",
        "provider_capacity",
        "provider_key_rejected",
        "model_unavailable",
        "unexpected_redirect",
        "request_rejected",
        "provider_response_invalid",
    ]
    status: int | None = None
    request_id: str | None = None
    usage: Usage | None = None
    rate_limits: RateLimits = field(default_factory=RateLimits)


class CompletionAdapter(Protocol):
    async def complete(
        self, request: CompletionRequest, key: SecretStr
    ) -> CompletionResult | ProviderFailure: ...


class ProviderAdapter(CompletionAdapter, ProviderKeyChecker, Protocol):
    pass
