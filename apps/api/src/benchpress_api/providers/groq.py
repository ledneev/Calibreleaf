"""The fixed Groq integration used to check keys, without an inference path."""

import logging
from dataclasses import dataclass
from http.cookiejar import DefaultCookiePolicy
from typing import Literal, Protocol

import anyio
import httpx2
from pydantic import SecretStr

from benchpress_api.models.provider_key import KeyErrorCode, Provider


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: Provider
    base_url: str


GROQ = ProviderSpec("groq", "https://api.groq.com/openai/v1/")
CONNECT_TIMEOUT = 3.0
CHECK_DEADLINE = 5.0


@dataclass(frozen=True, slots=True)
class KeyCheck:
    outcome: Literal["valid", "unverified", "rejected", "unexpected_redirect", "failed", "busy"]
    error: KeyErrorCode | None = None


class ProviderKeyChecker(Protocol):
    async def check_key(self, key: SecretStr) -> KeyCheck: ...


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
    client = httpx2.AsyncClient(
        base_url=GROQ.base_url,
        trust_env=False,
        follow_redirects=False,
        http1=True,
        http2=False,
        timeout=httpx2.Timeout(CHECK_DEADLINE, connect=CONNECT_TIMEOUT, pool=0.1),
        limits=httpx2.Limits(max_connections=10, max_keepalive_connections=5),
        transport=transport,
    )
    client.cookies.jar.set_policy(RejectAllCookies())
    return client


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
