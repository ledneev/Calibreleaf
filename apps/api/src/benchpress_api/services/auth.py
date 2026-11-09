"""Credential checks (ADR-0004, "Защита входа")."""

from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.clock import utc_now
from benchpress_api.errors import InvalidCredentials
from benchpress_api.models import User
from benchpress_api.repositories import users
from benchpress_api.security.passwords import PasswordHasher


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
