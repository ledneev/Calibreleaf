"""Groq's fixed HTTP boundary for key checks, completions and price inspection."""

import base64
import json
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from http.cookiejar import DefaultCookiePolicy
from time import monotonic
from typing import Annotated, Literal, cast

import anyio
import httpx2
from pydantic import BaseModel, Field, SecretStr, ValidationError, model_validator

from benchpress_api.models.provider_key import Provider
from benchpress_api.providers.base import (
    CompletionRequest,
    CompletionResult,
    FinishReason,
    ProviderFailure,
    ProviderTimings,
    RateLimits,
    Usage,
)
from benchpress_api.providers.base import KeyCheck as KeyCheck
from benchpress_api.providers.base import ProviderKeyChecker as ProviderKeyChecker
from benchpress_api.run_settings import RunSettings


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: Provider
    base_url: str


GROQ = ProviderSpec("groq", "https://api.groq.com/openai/v1/")
CONNECT_TIMEOUT = 3.0
CHECK_DEADLINE = 5.0
MODELS_URL = f"{GROQ.base_url}models"
RESPONSE_MAX_BYTES = 2 * 1024 * 1024
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
RATE_NUMBER = re.compile(r"[0-9]{1,9}")
RATE_RESET = re.compile(r"(?:[0-9]{1,9}(?:\.[0-9]{1,6})?(?:ms|s|m|h|d)){1,5}")
BEARER = re.compile(r"[!-~]{5,512}")
TokenCount = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]
Seconds = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]


class RejectAllCookies(DefaultCookiePolicy):
    # Reject both persistence and sending, even if a cookie was inserted into the jar.
    def set_ok(self, cookie: object, request: object) -> bool:
        return False

    def return_ok(self, cookie: object, request: object) -> bool:
        return False

    def domain_return_ok(self, domain: str, request: object) -> bool:
        return False

    def path_return_ok(self, path: str, request: object) -> bool:
        return False


class _DiscardTransportRecord(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Even the HTTP status reason phrase and response headers are provider-controlled.
        return False


_DROP_TRANSPORT = _DiscardTransportRecord()


def _configure_transport_logging() -> None:
    roots = ("httpx2", "httpcore2", "httpx", "httpcore")
    # Include the imported children as logger filters do not apply to descendant records.
    active = tuple(logging.root.manager.loggerDict)
    for name in {
        *roots,
        *(entry for entry in active if entry.startswith(tuple(r + "." for r in roots))),
    }:
        logger = logging.getLogger(name)
        logger.setLevel(logging.WARNING)
        # httpx remains available to other in-process callers, with WARNING as in ADR-0007.
        if name.split(".")[0] in ("httpx2", "httpcore2"):
            logger.addFilter(_DROP_TRANSPORT)
            # Later-created descendants inherit the namespace sink instead of the root logger.
            logger.handlers = [logging.NullHandler()]
            logger.propagate = False


def provider_client(transport: httpx2.AsyncBaseTransport | None = None) -> httpx2.AsyncClient:
    _configure_transport_logging()
    limits = httpx2.Limits(max_connections=10, max_keepalive_connections=5)
    client = httpx2.AsyncClient(
        base_url=GROQ.base_url,
        trust_env=False,
        follow_redirects=False,
        http1=True,
        http2=False,
        timeout=httpx2.Timeout(CHECK_DEADLINE, connect=CONNECT_TIMEOUT, pool=0.1),
        transport=transport
        if transport is not None
        else httpx2.AsyncHTTPTransport(
            trust_env=False, http1=True, http2=False, limits=limits, retries=0
        ),
    )
    client.cookies.jar.set_policy(RejectAllCookies())
    return client


@asynccontextmanager
async def open_groq(
    settings: RunSettings, *, transport: httpx2.AsyncBaseTransport | None = None
) -> AsyncGenerator["GroqAdapter"]:
    """Own one client for the caller's lifetime. Keep the API key check profile separate."""
    client = provider_client(transport)
    try:
        yield GroqAdapter(client, settings)
    finally:
        with anyio.move_on_after(settings.worker_shutdown_grace_seconds, shield=True):
            try:
                await client.aclose()
            except Exception:
                # The transport may expose unmapped cleanup errors. Drop their diagnostics.
                logging.getLogger(__name__).warning("Groq HTTP client cleanup failed")


class GroqKeyChecker:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self._client = client

    async def check_key(self, key: SecretStr) -> KeyCheck:
        # The deadline also covers pool wait, the response headers and stream exit.
        # Neither the provider response body nor exception carrying credentials leaves here.
        try:
            with anyio.fail_after(CHECK_DEADLINE):
                async with self._client.stream(
                    "GET", "models", headers={"Authorization": f"Bearer {key.get_secret_value()}"}
                ) as response:
                    status = response.status_code
        except httpx2.PoolTimeout:
            return KeyCheck("busy")
        except (TimeoutError, httpx2.TimeoutException):
            return KeyCheck("unverified", "provider_timeout")
        except httpx2.RequestError:
            return KeyCheck("unverified", "provider_network_error")

        if status == 200:
            return KeyCheck("valid")
        if status in (401, 403):
            return KeyCheck("rejected")
        if status == 429:
            return KeyCheck("unverified", "rate_limited")
        if status == 498 or 500 <= status < 600:
            return KeyCheck("unverified", "provider_unavailable")
        if 300 <= status < 400:
            return KeyCheck("unexpected_redirect")
        return KeyCheck("failed")


class _PromptDetails(BaseModel):
    cached_tokens: TokenCount | None = None


class _CompletionDetails(BaseModel):
    reasoning_tokens: TokenCount | None = None


class _Usage(BaseModel):
    prompt_tokens: TokenCount
    completion_tokens: TokenCount
    prompt_tokens_details: _PromptDetails | None = None
    completion_tokens_details: _CompletionDetails | None = None

    @model_validator(mode="after")
    def check_parts(self) -> "_Usage":
        if self.prompt_tokens_details and (self.prompt_tokens_details.cached_tokens or 0) > (
            self.prompt_tokens
        ):
            raise ValueError("cached tokens exceed prompt tokens")
        if (
            self.completion_tokens_details
            and (self.completion_tokens_details.reasoning_tokens or 0) > self.completion_tokens
        ):
            raise ValueError("reasoning tokens exceed completion tokens")
        return self

    def usage(self) -> Usage:
        return Usage(
            self.prompt_tokens,
            self.completion_tokens,
            self.prompt_tokens_details.cached_tokens if self.prompt_tokens_details else None,
            self.completion_tokens_details.reasoning_tokens
            if self.completion_tokens_details
            else None,
        )


class _Timings(BaseModel):
    queue_time: Seconds | None = None
    prompt_time: Seconds | None = None
    completion_time: Seconds | None = None
    total_time: Seconds | None = None


class _Message(BaseModel):
    content: str | None = None


class _Choice(BaseModel):
    message: _Message
    finish_reason: str


class _GroqId(BaseModel):
    id: str


def _object(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _payload(body: bytes) -> dict[str, object]:
    try:
        return _object(json.loads(body))
    except (ValueError, RecursionError):
        return {}


def _secret_forms(key: str) -> tuple[str, ...]:
    raw = key.encode("ascii")
    encoded = base64.b64encode(raw).decode().rstrip("=")
    url_encoded = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return key, encoded, url_encoded, raw.hex(), raw.hex().upper()


def _reflects_secret(value: str, secret_forms: tuple[str, ...]) -> bool:
    return any(secret in value for secret in secret_forms)


def _rate_limits(headers: httpx2.Headers, secret_forms: tuple[str, ...]) -> RateLimits:
    def compact(name: str, pattern: re.Pattern[str]) -> str | None:
        value = headers.get(name, "")
        if pattern.fullmatch(value) and not _reflects_secret(value, secret_forms):
            return value
        return None

    def count(name: str) -> int | None:
        value = compact(name, RATE_NUMBER)
        return int(value) if value is not None else None

    return RateLimits(
        count("retry-after"),
        count("x-ratelimit-remaining-requests"),
        count("x-ratelimit-remaining-tokens"),
        compact("x-ratelimit-reset-requests", RATE_RESET),
        compact("x-ratelimit-reset-tokens", RATE_RESET),
    )


async def _read_json(
    response: httpx2.Response, chunks: AsyncIterable[bytes] | None = None
) -> dict[str, object]:
    # Avoid decompressing a provider-controlled body before enforcing the byte limit.
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        return {}
    body = bytearray()
    async for chunk in response.aiter_bytes() if chunks is None else chunks:
        if len(body) + len(chunk) > RESPONSE_MAX_BYTES:
            return {}
        body.extend(chunk)
    return _payload(bytes(body))


def _status_failure(status: int, payload: dict[str, object], limits: RateLimits) -> ProviderFailure:
    if status in (401, 403):
        return ProviderFailure("provider_key_rejected", status)
    if status == 404 or (
        status == 400 and _object(payload.get("error")).get("code") == "model_not_found"
    ):
        return ProviderFailure("model_unavailable", status)
    if status == 413:
        return ProviderFailure("request_refused_by_provider", status)
    if status == 429:
        return ProviderFailure("rate_limited", status, rate_limits=limits)
    if status == 498:
        return ProviderFailure("provider_capacity", status)
    if 500 <= status < 600:
        return ProviderFailure("provider_unavailable", status)
    if 300 <= status < 400:
        return ProviderFailure("unexpected_redirect", status)
    return ProviderFailure("request_rejected", status)


def _completion(
    payload: dict[str, object],
    limits: RateLimits,
    secret_forms: tuple[str, ...],
    latency_ms: int,
    max_output_tokens: int,
) -> CompletionResult | ProviderFailure:
    try:
        request_id = _GroqId.model_validate(payload.get("x_groq")).id
    except ValidationError:
        request_id = None
    if request_id and (
        not REQUEST_ID.fullmatch(request_id) or _reflects_secret(request_id, secret_forms)
    ):
        request_id = None
    raw_usage = payload.get("usage")
    try:
        usage = _Usage.model_validate(raw_usage).usage()
    except ValidationError:
        return ProviderFailure("provider_response_invalid", 200, request_id, rate_limits=limits)
    invalid = ProviderFailure("provider_response_invalid", 200, request_id, usage, limits)
    if usage.output_tokens > max_output_tokens:
        # Preserve provider-reported usage for accounting even when the response is rejected.
        return invalid
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return invalid
    try:
        choice = _Choice.model_validate(cast(list[object], choices)[0])
        output = choice.message.content or ""
        output.encode("utf-8")
    except (ValidationError, UnicodeEncodeError):
        return invalid
    if "\x00" in output or _reflects_secret(output, secret_forms):
        return invalid
    reason = choice.finish_reason
    finish = (
        cast(FinishReason, reason)
        if reason in ("stop", "length", "content_filter", "tool_calls", "function_call")
        and not _reflects_secret(reason, secret_forms)
        else "unknown"
    )
    try:
        timing = _Timings.model_validate(raw_usage)
    except ValidationError:
        timing = _Timings()
    return CompletionResult(
        output,
        finish,
        usage,
        latency_ms,
        request_id,
        ProviderTimings(
            timing.queue_time, timing.prompt_time, timing.completion_time, timing.total_time
        ),
        limits,
    )


@dataclass(frozen=True, slots=True)
class PriceLookupFailure:
    code: Literal["price_lookup_timeout", "price_lookup_transport_error", "pricing_fields_missing"]
    status: int | None = None
    phase: Literal["before_headers", "reading_body", "closing_stream"] | None = None


class GroqAdapter(GroqKeyChecker):
    def __init__(self, client: httpx2.AsyncClient, settings: RunSettings) -> None:
        super().__init__(client)
        self._timeout = httpx2.Timeout(
            connect=settings.http_connect_timeout_s,
            read=settings.http_read_timeout_s,
            write=settings.http_write_timeout_s,
            pool=settings.http_pool_timeout_s,
        )
        self._deadline = (
            settings.http_connect_timeout_s
            + settings.http_write_timeout_s
            + settings.http_read_timeout_s
            + settings.call_deadline_margin_s
        )

    async def model_prices(
        self, key: SecretStr, models: set[str]
    ) -> dict[str, dict[str, str] | None] | ProviderFailure | PriceLookupFailure:
        """Return selected pricing fields for the operator's reviewed model IDs."""
        secret = key.get_secret_value()
        if not BEARER.fullmatch(secret):
            return ProviderFailure("invalid_request")
        status = None
        phase: Literal["before_headers", "reading_body", "closing_stream"] = "before_headers"
        try:
            with anyio.fail_after(CHECK_DEADLINE):
                async with self._client.stream(
                    "GET",
                    "models",
                    headers={"Authorization": f"Bearer {secret}", "Accept-Encoding": "identity"},
                ) as response:
                    status = response.status_code
                    phase = "reading_body"
                    # The decoded iterator closes the response as part of iteration. Read
                    # identity bytes directly so context exit owns the close phase.
                    stream = cast(httpx2.AsyncByteStream, response.stream)
                    payload = await _read_json(response, stream) if status == 200 else {}
                    phase = "closing_stream"
        except (httpx2.HTTPError, TimeoutError) as error:
            code = (
                "price_lookup_timeout"
                if isinstance(error, (httpx2.TimeoutException, TimeoutError))
                else "price_lookup_transport_error"
            )
            return PriceLookupFailure(code, status, phase)
        if status != 200:
            return _status_failure(status, {}, RateLimits())
        raw_models = payload.get("data")
        if not isinstance(raw_models, list):
            return ProviderFailure("provider_response_invalid", status)
        found: dict[str, dict[str, str] | None] = {}
        secret_forms = _secret_forms(secret)
        for value in cast(list[object], raw_models):
            entry = _object(value)
            model = entry.get("id")
            if not isinstance(model, str) or model not in models:
                continue
            if model in found:
                return ProviderFailure("provider_response_invalid", status)
            raw_prices = entry.get("pricing")
            if raw_prices is None:
                found[model] = None
                continue
            if not isinstance(raw_prices, dict):
                return ProviderFailure("provider_response_invalid", status)
            fields = cast(dict[str, object], raw_prices)
            if not {"prompt", "completion"} <= fields.keys():
                return PriceLookupFailure("pricing_fields_missing", status)
            prices: dict[str, str] = {}
            for name in ("prompt", "completion", "input_cache_read"):
                price = fields.get(name)
                if price is None and name == "input_cache_read":
                    continue
                if not isinstance(price, str) or _reflects_secret(price, secret_forms):
                    return ProviderFailure("provider_response_invalid", status)
                prices[name] = price
            found[model] = prices
        return found

    async def complete(
        self, request: CompletionRequest, key: SecretStr
    ) -> CompletionResult | ProviderFailure:
        secret = key.get_secret_value()
        if not BEARER.fullmatch(secret):
            return ProviderFailure("invalid_request")
        secret_forms = _secret_forms(secret)
        started = monotonic()
        status = None
        limits = RateLimits()
        try:
            with anyio.fail_after(self._deadline):
                async with self._client.stream(
                    "POST",
                    "chat/completions",
                    headers={"Authorization": f"Bearer {secret}", "Accept-Encoding": "identity"},
                    json={
                        "model": request.model,
                        "messages": [
                            {"role": "system", "content": request.system},
                            {"role": "user", "content": request.user},
                        ],
                        "temperature": request.temperature,
                        "max_completion_tokens": request.max_output_tokens,
                        "stream": False,
                    },
                    timeout=self._timeout,
                ) as response:
                    status = response.status_code
                    limits = _rate_limits(response.headers, secret_forms)
                    payload = await _read_json(response) if status in (200, 400) else {}
        except (httpx2.ConnectTimeout, httpx2.ConnectError, httpx2.PoolTimeout):
            if status is not None:
                return (
                    _status_failure(status, {}, limits)
                    if status != 200
                    else ProviderFailure("outcome_unknown", status)
                )
            return ProviderFailure("provider_unreachable")
        except (httpx2.HTTPError, TimeoutError):
            # Never keep the exception, request, response or its traceback in the outcome.
            if status is not None and status != 200:
                return _status_failure(status, {}, limits)
            return ProviderFailure("outcome_unknown")
        if status != 200:
            return _status_failure(status, payload, limits)
        return _completion(
            payload,
            limits,
            secret_forms,
            round((monotonic() - started) * 1000),
            request.max_output_tokens,
        )
