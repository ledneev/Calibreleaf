"""Password hashing and password policy (ADR-0004, "РџР°СЂРѕР»Рё").

Hashing is CPU- and memory-bound (argon2id, 64 MiB per call), so it runs in a worker
thread, at most `hash_concurrency` at a time. Requests that cannot get a slot wait in
a bounded queue; when the queue is full or the wait times out they get `HashingBusy`
(503 + Retry-After) instead of piling up.
"""

import functools
import math
import secrets
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.resources import files

import anyio
import anyio.to_thread
from argon2 import PasswordHasher as Argon2Hasher
from argon2 import Type
from argon2.exceptions import InvalidHashError, VerificationError

from benchpress_api.errors import HashingBusy, WeakPassword
from benchpress_api.settings import Settings

MIN_LENGTH = 12
MAX_LENGTH = 128


@dataclass(frozen=True, slots=True)
class VerifyResult:
    ok: bool
    # Set when the stored hash used outdated parameters and must be replaced.
    new_hash: str | None = None


class PasswordHasher:
    def __init__(self, settings: Settings) -> None:
        self._argon2 = Argon2Hasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_cost,
            parallelism=settings.argon2_parallelism,
            hash_len=settings.argon2_hash_len,
            salt_len=settings.argon2_salt_len,
            type=Type.ID,
        )
        self._slots = anyio.Semaphore(settings.hash_concurrency)
        self._queue_limit = settings.hash_queue_limit
        self._queue_timeout = settings.hash_queue_timeout
        self._waiting = 0
        self._dummy_hash: str | None = None

    async def init_dummy_hash(self) -> None:
        """Compute, with the current parameters, the hash checked when a user does not exist.

        Done at startup rather than hard-coded, so that "no such user" and "wrong
        password" keep taking the same time after the parameters change.
        """
        self._dummy_hash = await self.hash(secrets.token_urlsafe(16))

    @asynccontextmanager
    async def slot(self) -> AsyncGenerator[None]:
        """Hold one hashing slot. Raises `HashingBusy` instead of waiting without bound."""
        try:
            self._slots.acquire_nowait()
        except anyio.WouldBlock:
            if self._waiting >= self._queue_limit:
                raise HashingBusy(self._retry_after) from None
            self._waiting += 1
            try:
                with anyio.fail_after(self._queue_timeout):
                    await self._slots.acquire()
            except TimeoutError:
                raise HashingBusy(self._retry_after) from None
            finally:
                self._waiting -= 1
        try:
            yield
        finally:
            self._slots.release()

    async def hash(self, password: str) -> str:
        return await self._run(self._argon2.hash, password)

    async def verify(self, stored_hash: str, password: str) -> VerifyResult:
        return await self._run(self._verify_sync, stored_hash, password)

    async def verify_dummy(self, password: str) -> None:
        """Spend the same work as a real check, for a user that does not exist."""
        if self._dummy_hash is None:
            raise RuntimeError("init_dummy_hash() was not called at startup")
        await self.verify(self._dummy_hash, password)

    @property
    def _retry_after(self) -> int:
        return max(1, math.ceil(self._queue_timeout))

    def _verify_sync(self, stored_hash: str, password: str) -> VerifyResult:
        try:
            self._argon2.verify(stored_hash, password)
        except (VerificationError, InvalidHashError):
            return VerifyResult(ok=False)
        if self._argon2.check_needs_rehash(stored_hash):
            return VerifyResult(ok=True, new_hash=self._argon2.hash(password))
        return VerifyResult(ok=True)

    async def _run[*Args, R](self, fn: Callable[[*Args], R], *args: *Args) -> R:
        async with self.slot():
            return await anyio.to_thread.run_sync(fn, *args)


@functools.cache
def _common_passwords() -> frozenset[str]:
    # SecLists 100k-most-used-passwords-NCSC.txt (MIT, see common_passwords.LICENSE),
    # casefolded and reduced to the 12..128 characters the length rule can accept.
    text = (
        files("benchpress_api.security")
        .joinpath("common_passwords.txt")
        .read_text(encoding="utf-8")
    )
    return frozenset(line for line in text.split("\n") if line)


def check_new_password(password: str) -> None:
    """Raise `WeakPassword` if a new password breaks the policy. Never truncates."""
    if len(password) < MIN_LENGTH:
        raise WeakPassword("too_short")
    if len(password) > MAX_LENGTH:
        raise WeakPassword("too_long")
    if password.strip().casefold() in _common_passwords():
        raise WeakPassword("too_common")
