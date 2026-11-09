"""Login rate limiting by account and by IP (ADR-0004, "Защита входа").

Exponential delay instead of a hard lockout, so nobody can lock someone else out:
after `free_failures` failures in a window, each further attempt must wait
2^(failures - free_failures) seconds (capped) after the last failure.

Counters live in Postgres, one row per (kind, key HMAC, window). Every attempt is
counted as a failure up front (`reserve`, atomically, before hashing) and given back
when the password turns out right (`confirm_success`). They use their own short
transactions, independent of the request transaction.
"""

import hashlib
import hmac
import ipaddress
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.errors import RateLimited
from benchpress_api.models import LoginAttempt
from benchpress_api.repositories.users import normalize_email
from benchpress_api.settings import Settings

CLEANUP_BATCH = 1000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Limit:
    kind: str
    window: timedelta
    free_failures: int
    max_delay: timedelta

    def window_start(self, now: datetime) -> datetime:
        windows = (now - _EPOCH) // self.window
        return _EPOCH + windows * self.window

    def delay(self, failures: int) -> timedelta:
        """Wait required after the last failure, given failures so far in the window."""
        if failures < self.free_failures:
            return timedelta()
        exponent = failures - self.free_failures
        max_seconds = self.max_delay.total_seconds()
        # Cap the exponent first so huge counters cannot overflow.
        seconds = max_seconds if exponent >= 63 else min(2.0**exponent, max_seconds)
        return timedelta(seconds=seconds)


@dataclass(frozen=True, slots=True)
class Key:
    limit: Limit
    key_hash: bytes


def ip_key(ip: str | None) -> str:
    """The IP part of the key. IPv6 collapses to its /64: a client usually owns the subnet."""
    if ip is None:
        return "unknown"
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return f"invalid:{ip}"
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{address}/64", strict=False))
    return str(address)


class RateLimiter:
    def __init__(self, settings: Settings, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._secret = settings.rate_limit_key_secret.get_secret_value().encode()
        self._sessions = sessions
        max_delay = settings.login_max_delay
        self.account = Limit(
            "account",
            settings.login_account_window,
            settings.login_account_free_failures,
            max_delay,
        )
        self.ip = Limit("ip", settings.login_ip_window, settings.login_ip_free_failures, max_delay)
        self._retention = max(self.account.window, self.ip.window)

    def keys(self, *, email: str, ip: str | None) -> tuple[Key, Key]:
        """(account key, IP key). Only HMACs are stored, never the e-mail or address."""
        return (
            Key(self.account, self._hash("account", normalize_email(email))),
            Key(self.ip, self._hash("ip", ip_key(ip))),
        )

    async def reserve(self, keys: tuple[Key, ...], now: datetime) -> None:
        """Count this attempt as a failure before any hashing, or raise `RateLimited`.

        Check and increment happen under a row lock in one transaction, so concurrent
        attempts queue on the counter and each sees the ones before it. Checking first
        and recording after the hash would let a parallel burst through on one stale
        count (security review of PR #6, HIGH-2). A rejected attempt is not counted:
        the exception rolls the transaction back. Also trims stale counters.
        """
        async with self._sessions() as db, db.begin():
            await self._cleanup(db, now)
            wait = timedelta()
            # Same order for every request (account, then IP), so locks cannot deadlock.
            for key in keys:
                pk = (key.limit.kind, key.key_hash, key.limit.window_start(now))
                await db.execute(
                    insert(LoginAttempt)
                    .values(
                        kind=pk[0],
                        key_hash=pk[1],
                        window_start=pk[2],
                        failures=0,
                        last_failure_at=now,
                    )
                    .on_conflict_do_nothing()
                )
                row = await db.get(LoginAttempt, pk, with_for_update=True, populate_existing=True)
                if row is None:  # inserted or already present just above
                    raise RuntimeError("login_attempts row vanished under lock")
                delay = key.limit.delay(row.failures)
                # Only a real delay can block: a concurrent attempt may have stamped
                # last_failure_at a moment after this request's `now`.
                if delay > timedelta():
                    wait = max(wait, row.last_failure_at + delay - now)
                row.failures += 1
                row.last_failure_at = now
            if wait > timedelta():
                raise RateLimited(retry_after=max(1, math.ceil(wait.total_seconds())))

    async def confirm_success(self, keys: tuple[Key, ...], now: datetime) -> None:
        """The password was right: clear the account counter and give back the IP slot
        reserved for this attempt."""
        account_key, ip_key_ = keys
        async with self._sessions() as db, db.begin():
            await db.execute(
                delete(LoginAttempt).where(
                    LoginAttempt.kind == account_key.limit.kind,
                    LoginAttempt.key_hash == account_key.key_hash,
                )
            )
            await self._give_back(db, ip_key_, now)

    async def release(self, keys: tuple[Key, ...], now: datetime) -> None:
        """The password was never checked (hashing queue full): undo the reservation, so
        server overload does not count against the user."""
        async with self._sessions() as db, db.begin():
            for key in keys:
                await self._give_back(db, key, now)

    async def _give_back(self, db: AsyncSession, key: Key, now: datetime) -> None:
        current = (
            LoginAttempt.kind == key.limit.kind,
            LoginAttempt.key_hash == key.key_hash,
            LoginAttempt.window_start == key.limit.window_start(now),
        )
        await db.execute(
            update(LoginAttempt).where(*current).values(failures=LoginAttempt.failures - 1)
        )
        await db.execute(delete(LoginAttempt).where(*current, LoginAttempt.failures <= 0))

    async def _cleanup(self, db: AsyncSession, now: datetime) -> None:
        """Delete up to CLEANUP_BATCH counters older than the longest window."""
        pk = (LoginAttempt.kind, LoginAttempt.key_hash, LoginAttempt.window_start)
        stale = (
            select(*pk)
            .where(LoginAttempt.window_start < now - self._retention)
            .limit(CLEANUP_BATCH)
        )
        await db.execute(delete(LoginAttempt).where(tuple_(*pk).in_(stale)))

    def _hash(self, kind: str, value: str) -> bytes:
        return hmac.new(self._secret, f"{kind}\0{value}".encode(), hashlib.sha256).digest()
