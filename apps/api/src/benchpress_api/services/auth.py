"""Credential checks (ADR-0004, "Защита входа")."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.clock import utc_now
from benchpress_api.errors import InvalidCredentials, NotAuthenticated
from benchpress_api.models import User
from benchpress_api.repositories import users
from benchpress_api.security.passwords import PasswordHasher, check_new_password
from benchpress_api.security.rate_limit import RateLimiter
from benchpress_api.services import sessions


async def authenticate(db: AsyncSession, hasher: PasswordHasher, email: str, password: str) -> User:
    """The user with these credentials, or `InvalidCredentials`.

    Unknown e-mail and wrong password are indistinguishable: same error, and a hash is
    verified in both cases (against the startup dummy hash when there is no user).
    """
    user = await users.get_by_email(db, email)
    if user is None:
        await hasher.verify_dummy(password)
        raise InvalidCredentials
    result = await hasher.verify(user.password_hash, password)
    if not result.ok:
        raise InvalidCredentials
    if result.new_hash is not None:
        user.password_hash = result.new_hash
        user.updated_at = utc_now()
        await db.flush()
    return user


async def authenticate_rate_limited(
    db: AsyncSession,
    hasher: PasswordHasher,
    limiter: RateLimiter,
    *,
    email: str,
    password: str,
    ip: str | None,
) -> User:
    """`authenticate` behind the login rate limit, shared by login and re-authentication.

    Order (ADR-0004): rate limit first (429 without hashing), then the hash (503 if the
    queue is full), then the attempt is recorded.
    """
    now = utc_now()
    keys = limiter.keys(email=email, ip=ip)
    await limiter.check(keys, now)
    try:
        user = await authenticate(db, hasher, email, password)
    except InvalidCredentials:
        await limiter.record_failure(keys, now)
        raise
    await limiter.record_success(keys[0], now)
    return user


async def change_password(
    db: AsyncSession,
    hasher: PasswordHasher,
    *,
    user_id: uuid.UUID,
    new_password: str,
    current_session_id: uuid.UUID,
) -> None:
    """Set a new password and revoke every other session of the user (ADR-0004).

    The caller must have checked recent re-authentication.
    """
    check_new_password(new_password)
    user = await users.get(db, user_id)
    if user is None:
        raise NotAuthenticated
    now = utc_now()
    user.password_hash = await hasher.hash(new_password)
    user.updated_at = now
    await db.flush()
    await sessions.revoke_all(db, user_id=user_id, now=now, keep=current_session_id)
