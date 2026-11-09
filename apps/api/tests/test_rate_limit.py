from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.main import create_app
from benchpress_api.models import LoginAttempt, UserSession
from benchpress_api.security.rate_limit import CLEANUP_BATCH, Limit, ip_key
from benchpress_api.settings import Settings

from world import PASSWORD, World, login

pytestmark = pytest.mark.anyio

Sessions = async_sessionmaker[AsyncSession]
WRONG = "definitely not the password"


# --- pure functions -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ip", "key"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),  # same /64, same key
        ("::ffff:203.0.113.7", "203.0.113.7"),
        (None, "unknown"),
    ],
)
def test_ip_key(ip: str | None, key: str) -> None:
    assert ip_key(ip) == key


def test_delay_is_exponential_after_the_free_failures_and_capped() -> None:
    limit = Limit("account", timedelta(hours=24), 5, timedelta(minutes=15))
    delays = [limit.delay(n).total_seconds() for n in range(4, 9)]
    assert delays == [0, 1, 2, 4, 8]
    assert limit.delay(10_000) == timedelta(minutes=15)


def test_prod_rejects_the_dev_key_secret() -> None:
    with pytest.raises(ValidationError, match="rate_limit_key_secret"):
        Settings(environment="prod", csrf_secret=SecretStr("x" * 32))


def test_wildcard_proxy_is_rejected() -> None:
    with pytest.raises(ValidationError, match="not allowed"):
        Settings(forwarded_allow_ips=["*"])


# --- through the login endpoint -------------------------------------------------------

ClientFactory = Callable[..., Awaitable[AsyncClient]]


@pytest.fixture
async def make_client(alice: World, settings: Settings) -> AsyncIterator[ClientFactory]:
    """A client for an app built with setting overrides, connecting from `client_ip`."""
    async with AsyncExitStack() as stack:

        async def make(client_ip: str = "203.0.113.7", **overrides: Any) -> AsyncClient:
            application: FastAPI = create_app(settings.model_copy(update=overrides))
            await stack.enter_async_context(application.router.lifespan_context(application))
            transport = ASGITransport(app=application, client=(client_ip, 40000))
            return await stack.enter_async_context(
                AsyncClient(
                    transport=transport,
                    base_url="http://test",
                    headers={"Sec-Fetch-Site": "same-origin"},
                )
            )

        yield make


async def _attempts(db: Sessions) -> list[tuple[str, int]]:
    async with db() as s:
        rows = await s.execute(
            select(LoginAttempt.kind, LoginAttempt.failures).order_by(LoginAttempt.kind)
        )
        return [(r.kind, r.failures) for r in rows]


async def test_account_limit_answers_429_before_hashing(
    alice: World, client: AsyncClient, app_sessions: Sessions, verify_calls: list[str]
) -> None:
    for _ in range(5):
        assert (await login(client, "alice@example.com", WRONG)).status_code == 401
    # Failures are counted although each failed login rolled its transaction back.
    assert await _attempts(app_sessions) == [("account", 5), ("ip", 5)]

    verify_calls.clear()
    limited = await login(client, "alice@example.com")  # even the right password waits

    assert limited.status_code == 429
    assert limited.json() == {"error": {"code": "rate_limited"}}
    assert int(limited.headers["Retry-After"]) >= 1
    assert verify_calls == []


async def test_waiting_out_the_delay_allows_a_retry_and_success_resets_the_account(
    alice: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    for _ in range(5):
        await login(client, "alice@example.com", WRONG)
    async with app_sessions() as s, s.begin():
        await s.execute(
            update(LoginAttempt).values(last_failure_at=utc_now() - timedelta(seconds=2))
        )

    assert (await login(client, "alice@example.com")).status_code == 200
    # The IP counter keeps its failures; the account counter is cleared.
    assert await _attempts(app_sessions) == [("ip", 5)]


async def test_ip_limit_covers_unknown_accounts(make_client: ClientFactory) -> None:
    client = await make_client(login_ip_free_failures=3)
    for n in range(3):
        assert (await login(client, f"nobody{n}@example.com")).status_code == 401

    assert (await login(client, "someone-else@example.com")).status_code == 429
    other_ip = await make_client("198.51.100.9", login_ip_free_failures=3)
    assert (await login(other_ip, "someone-else@example.com")).status_code == 401


async def test_neither_email_nor_ip_is_stored(
    alice: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    await login(client, "alice@example.com", WRONG)
    async with app_sessions() as s:
        hashes = (await s.scalars(select(LoginAttempt.key_hash))).all()
    assert len(hashes) == 2
    for key_hash in hashes:
        assert b"alice" not in key_hash and b"127.0.0.1" not in key_hash
        assert len(key_hash) == 32  # HMAC-SHA256


async def test_stale_counters_are_deleted_in_batches(
    alice: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    old = utc_now() - timedelta(hours=25)
    async with app_sessions() as s, s.begin():
        s.add_all(
            LoginAttempt(
                kind="ip",
                key_hash=n.to_bytes(32, "big"),
                window_start=old,
                failures=1,
                last_failure_at=old,
            )
            for n in range(CLEANUP_BATCH + 200)
        )

    async def count() -> int:
        async with app_sessions() as s:
            return await s.scalar(select(func.count()).select_from(LoginAttempt)) or 0

    await login(client, "alice@example.com")
    assert await count() == 200
    await login(client, "alice@example.com")
    assert await count() == 0


async def _session_ip(db: Sessions) -> str | None:
    async with db() as s:
        return await s.scalar(select(func.host(UserSession.ip)))


async def test_forged_forwarded_for_from_an_untrusted_peer_is_ignored(
    make_client: ClientFactory, app_sessions: Sessions
) -> None:
    client = await make_client("203.0.113.5", forwarded_allow_ips=["127.0.0.1"])
    response = await client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": PASSWORD},
        headers={"X-Forwarded-For": "198.51.100.1"},
    )

    assert response.status_code == 200
    assert await _session_ip(app_sessions) == "203.0.113.5"


async def test_forwarded_for_from_a_trusted_proxy_is_used(
    make_client: ClientFactory, app_sessions: Sessions
) -> None:
    client = await make_client("127.0.0.1", forwarded_allow_ips=["127.0.0.1"])
    response = await client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": PASSWORD},
        # The client forged the left entry; the trusted proxy appended the real address.
        headers={"X-Forwarded-For": "10.6.6.6, 198.51.100.1"},
    )

    assert response.status_code == 200
    assert await _session_ip(app_sessions) == "198.51.100.1"
