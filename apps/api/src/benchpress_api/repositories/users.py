"""Users are not tenant-scoped; access goes through the auth layer only."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models import User


def normalize_email(email: str) -> str:
    """The one normalization used for storage and lookup (matches ck_users_email_normalized)."""
    return email.strip().lower()


async def get_by_email(db: AsyncSession, email: str) -> User | None:
    return await db.scalar(select(User).where(User.email == normalize_email(email)))


async def get(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await db.get(User, user_id)
