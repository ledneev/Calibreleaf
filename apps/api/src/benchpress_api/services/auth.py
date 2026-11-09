"""Credential checks (ADR-0004, "Защита входа").

Password checks never hold a pooled connection while hashing: the account is loaded in
a short transaction, the hash is computed with no connection held, and the result is
written in another short transaction. Hashing can wait in a queue for seconds; holding
a connection meanwhile would let a burst of logins exhaust the pool for the whole API.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import ColumnElement, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.errors import HashingBusy, InvalidCredentials, NotAuthenticated
from benchpress_api.models import User
from benchpress_api.repositories import users
from benchpress_api.security.passwords import PasswordHasher, check_new_password
from benchpress_api.security.rate_limit import RateLimiter
from benchpress_api.services import sessions

Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class Account:
    id: uuid.UUID
    email: str
    password_hash: str


async def _load(db: Sessions, condition: ColumnElement[bool]) -> Account | None:
    async with db() as s:
        row = (
            await s.execute(select(User.id, User.email, User.password_hash).where(condition))
        ).first()
    return Account(id=row.id, email=row.email, password_hash=row.password_hash) if row else None


async def find_by_email(db: Sessions, email: str) -> Account | None:
    return await _load(db, User.email == users.normalize_email(email))


async def find_by_id(db: Sessions, user_id: uuid.UUID) -> Account | None:
    return await _load(db, User.id == user_id)


async def verify_password(
    db: Sessions,
    hasher: PasswordHasher,
    limiter: RateLimiter,
    *,
    account: Account | None,
    key_email: str,
    password: str,
    ip: str | None,
) -> Account:
    """Check a password behind the login rate limit; shared by login and re-authentication.

    Order (ADR-0004): rate limit first (429 without hashing; the attempt is counted
    atomically at this point), then the hash (503 if the queue is full), then a correct
    password gives the attempt back. Unknown account and wrong password are
    indistinguishable: same error, and a hash is verified in both cases (the startup
    dummy hash when there is no account). `key_email` is the e-mail the rate limit is
    keyed by: what the client typed at login, the account's own at re-authentication.
    """
    now = utc_now()
    keys = limiter.keys(email=key_email, ip=ip)
    # Counted as a failure now; given back below if the password is right.
    await limiter.reserve(keys, now)
    try:
        if account is None:
            await hasher.verify_dummy(password)
            raise InvalidCredentials
        result = await hasher.verify(account.password_hash, password)
    except HashingBusy:
        await limiter.release(keys, now)
        raise
    if not result.ok:
        raise InvalidCredentials
    if result.new_hash is not None:
        async with db() as s, s.begin():
            await s.execute(
                update(User)
                .where(User.id == account.id)
                .values(password_hash=result.new_hash, updated_at=now)
            )
    await limiter.confirm_success(keys, now)
    return account


async def change_password(
    db: AsyncSession,
    hasher: PasswordHasher,
    *,
    user_id: uuid.UUID,
    new_password: str,
    current_session_id: uuid.UUID,
) -> None:
    """Set a new password and revoke every other session of the user (ADR-0004).

    The caller must have checked recent re-authentication. The hash is computed before
    the request transaction touches the database, so no connection waits on hashing.
    """
    check_new_password(new_password)
    new_hash = await hasher.hash(new_password)
    user = await users.get(db, user_id)
    if user is None:
        raise NotAuthenticated
    now = utc_now()
    user.password_hash = new_hash
    user.updated_at = now
    await db.flush()
    await sessions.revoke_all(db, user_id=user_id, now=now, keep=current_session_id)
