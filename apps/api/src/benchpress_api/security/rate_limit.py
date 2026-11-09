"""Login rate limiting by account and by IP (ADR-0004, "Защита входа").

Exponential delay instead of a hard lockout, so nobody can lock someone else out:
after `free_failures` failures in a window, each further attempt must wait
2^(failures - free_failures) seconds (capped) after the last failure.

Counters live in Postgres, one row per (kind, key HMAC, window). They are written in
their own transaction: a failed login rolls the request transaction back, and the
failure must be counted anyway.
"""

import hashlib
import hmac
import ipaddress
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, tuple_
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

    async def check(self, keys: tuple[Key, ...], now: datetime) -> None:
        """Raise `RateLimited` if any key must still wait. Also trims stale counters."""
        async with self._sessions() as db, db.begin():
            await self._cleanup(db, now)
            wait = timedelta()
            for key in keys:
                row = await db.get(
                    LoginAttempt, (key.limit.kind, key.key_hash, key.limit.window_start(now))
                )
                if row is not None:
                    remaining = row.last_failure_at + key.limit.delay(row.failures) - now
                    wait = max(wait, remaining)
        if wait > timedelta():
            raise RateLimited(retry_after=max(1, math.ceil(wait.total_seconds())))

    async def record_failure(self, keys: tuple[Key, ...], now: datetime) -> None:
        async with self._sessions() as db, db.begin():
            for key in keys:
                stmt = insert(LoginAttempt).values(
                    kind=key.limit.kind,
                    key_hash=key.key_hash,
                    window_start=key.limit.window_start(now),
                    failures=1,
                    last_failure_at=now,
                )
                await db.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["kind", "key_hash", "window_start"],
                        set_={"failures": LoginAttempt.failures + 1, "last_failure_at": now},
                    )
                )

    async def record_success(self, account_key: Key, now: datetime) -> None:
        """A correct password clears the account counter; the IP counter stays."""
        async with self._sessions() as db, db.begin():
            await db.execute(
                delete(LoginAttempt).where(
                    LoginAttempt.kind == account_key.limit.kind,
                    LoginAttempt.key_hash == account_key.key_hash,
                )
            )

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
