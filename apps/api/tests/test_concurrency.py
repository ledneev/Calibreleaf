"""Concurrency limits of the request path (security review of PR #6, HIGH-1).

A request must never hold one pooled connection while waiting for another: under load
every request would hold one and wait forever for a second, and the whole API would
time out. The pool here is deliberately tiny so such nesting shows up as errors.
"""

from collections.abc import Awaitable, Callable

import anyio
import pytest
from httpx import AsyncClient

from world import ClientFactory, World, login, sign_in

pytestmark = pytest.mark.anyio

TINY_POOL = {"database_pool_size": 2, "database_max_overflow": 0, "database_pool_timeout": 5.0}
PARALLEL = 12


async def _parallel(n: int, request: Callable[[int], Awaitable[int]]) -> list[int]:
    codes: list[int] = []

    async def one(i: int) -> None:
        codes.append(await request(i))

    with anyio.fail_after(60):
        async with anyio.create_task_group() as tg:
            for i in range(n):
                tg.start_soon(one, i)
    return sorted(codes)


async def test_parallel_logins_do_not_exhaust_the_pool(make_client: ClientFactory) -> None:
    client = await make_client(**TINY_POOL)

    async def attempt(i: int) -> int:
        # Different accounts, so the per-account limit does not interfere.
        return (await login(client, f"nobody{i}@example.com", "wrong password 123")).status_code

    assert await _parallel(PARALLEL, attempt) == [401] * PARALLEL


async def test_parallel_guesses_cannot_outrun_the_account_limit(
    alice: World, client: AsyncClient, verify_calls: list[str]
) -> None:
    """HIGH-2: with 5 free failures, a burst of 7 parallel guesses gets 5 hashes, not 7."""

    async def guess(_: int) -> int:
        return (await login(client, "alice@example.com", "wrong password 123")).status_code

    codes = await _parallel(7, guess)

    assert codes == [401] * 5 + [429] * 2
    assert len(verify_calls) == 5


async def test_parallel_authenticated_reads_do_not_exhaust_the_pool(
    make_client: ClientFactory,
) -> None:
    client: AsyncClient = await make_client(**TINY_POOL)
    await sign_in(client, "alice@example.com")

    async def read(_: int) -> int:
        return (await client.get("/api/auth/session")).status_code

    assert await _parallel(PARALLEL, read) == [200] * PARALLEL
