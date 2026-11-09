"""Server-side sessions (ADR-0004, "Сессии").

The cookie carries a 256-bit random token; the database keeps only its SHA-256. A fast
hash is enough because the token has full entropy, unlike a password.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models import UserSession
from benchpress_api.settings import Settings


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


@dataclass(frozen=True, slots=True)
class CreatedSession:
    token: str  # goes into the cookie, never stored
    session: UserSession


async def create(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    now: datetime,
    settings: Settings,
    user_agent: str | None,
    ip: str | None,
) -> CreatedSession:
    """Always a new session with a new token: login never reuses one (no fixation)."""
    token = secrets.token_urlsafe(32)
    row = UserSession(
        user_id=user_id,
        token_hash=hash_token(token),
        created_at=now,
        last_seen_at=now,
        expires_at=now + settings.session_absolute_timeout,
        reauthenticated_at=now,
        user_agent=user_agent,
        ip=ip,
    )
    db.add(row)
    await db.flush()
    return CreatedSession(token=token, session=row)


async def resolve(
    db: AsyncSession, token: str, *, now: datetime, settings: Settings
) -> UserSession | None:
    """The live session for a cookie token, or None if unknown, expired or revoked.

    Refreshes last_seen_at at most once per `session_touch_interval`.
    """
    row = await db.scalar(
        select(UserSession).where(
            UserSession.token_hash == hash_token(token),
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            UserSession.last_seen_at > now - settings.session_idle_timeout,
        )
    )
    if row is not None and now - row.last_seen_at >= settings.session_touch_interval:
        row.last_seen_at = now
        await db.flush()
    return row


async def list_live(
    db: AsyncSession, user_id: uuid.UUID, *, now: datetime, settings: Settings
) -> list[UserSession]:
    rows = await db.scalars(
        select(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            UserSession.last_seen_at > now - settings.session_idle_timeout,
        )
        .order_by(UserSession.last_seen_at.desc(), UserSession.id)
    )
    return list(rows)


async def mark_reauthenticated(db: AsyncSession, session_id: uuid.UUID, now: datetime) -> None:
    await db.execute(
        update(UserSession).where(UserSession.id == session_id).values(reauthenticated_at=now)
    )


async def delete_session(db: AsyncSession, session_id: uuid.UUID) -> None:
    """Logout: the row is gone, not just the cookie."""
    await db.execute(delete(UserSession).where(UserSession.id == session_id))


async def revoke(
    db: AsyncSession, *, user_id: uuid.UUID, session_id: uuid.UUID, now: datetime
) -> bool:
    """Revoke one of the user's own sessions. False if there was no such live session."""
    revoked = await db.scalars(
        update(UserSession)
        .where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
        .returning(UserSession.id)
    )
    return revoked.first() is not None


async def revoke_all(
    db: AsyncSession, *, user_id: uuid.UUID, now: datetime, keep: uuid.UUID | None = None
) -> None:
    """Revoke every live session of the user, optionally except the current one."""
    stmt = update(UserSession).where(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    )
    if keep is not None:
        stmt = stmt.where(UserSession.id != keep)
    await db.execute(stmt.values(revoked_at=now))
