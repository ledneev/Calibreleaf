"""At most one operation per key at a time, inside this process.

For work that must not be multiplied by concurrent requests sharing one key, without
holding a database connection meanwhile (a Postgres advisory lock would need one for
the whole duration). Single event loop: the check and the insert have no await between
them, so they cannot interleave. Several API processes allow one per process each.
"""

from collections.abc import Generator
from contextlib import contextmanager

import anyio

from benchpress_api.errors import HashingBusy, RetryLater, UploadsBusy


class InFlight:
    def __init__(self, retry_after: int = 1, busy: type[RetryLater] = HashingBusy) -> None:
        self._keys: set[bytes] = set()
        self._retry_after = retry_after
        self._busy = busy

    @contextmanager
    def hold(self, key: bytes) -> Generator[None]:
        """Raises `busy` (503 + Retry-After) if the key is already held."""
        if key in self._keys:
            raise self._busy(self._retry_after)
        self._keys.add(key)
        try:
            yield
        finally:
            self._keys.discard(key)


class Slots:
    """At most `count` holders at once in this process; no waiting, the rest are refused."""

    def __init__(self, count: int, retry_after: int = 5) -> None:
        self._semaphore = anyio.Semaphore(count)
        self._retry_after = retry_after

    @contextmanager
    def hold(self) -> Generator[None]:
        """Raises `UploadsBusy` (503 + Retry-After) when every slot is taken."""
        try:
            self._semaphore.acquire_nowait()
        except anyio.WouldBlock:
            raise UploadsBusy(self._retry_after) from None
        try:
            yield
        finally:
            self._semaphore.release()


class KeyedSlots:
    """At most `limit` holders per key at once in this process; the rest are refused."""

    def __init__(
        self, limit: int, retry_after: int = 5, busy: type[RetryLater] = UploadsBusy
    ) -> None:
        self._limit = limit
        self._held: dict[bytes, int] = {}
        self._retry_after = retry_after
        self._busy = busy

    @contextmanager
    def hold(self, key: bytes) -> Generator[None]:
        """Raises the configured busy error when the key already has `limit`."""
        count = self._held.get(key, 0)
        if count >= self._limit:
            raise self._busy(self._retry_after)
        self._held[key] = count + 1
        try:
            yield
        finally:
            remaining = self._held[key] - 1
            if remaining:
                self._held[key] = remaining
            else:
                del self._held[key]
