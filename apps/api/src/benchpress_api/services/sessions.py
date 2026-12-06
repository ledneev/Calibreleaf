"""Server-side sessions (ADR-0004, "Сессии").

The cookie carries a 256-bit random token; the database keeps only its SHA-256. A fast
hash is enough because the token has full entropy, unlike a password.

Re-authentication time is database time, both when it is written and when it is checked,
so the API process clock cannot shift the 15-minute window (step e1). The stamp is
`statement_timestamp()`, not `now()`: `now()` is the start of the transaction, and the
request transaction may start before a slow password check, which would back-date it.
The seconds left are read against `now()`: in `resolve` the SELECT is the first statement of
its own short transaction, so `now()` equals the time of that SELECT, and every check in one
request sees one fixed time; in `reauthentication_remaining_for` (the answer of login and
accept-new) `now()` is the start of the transaction that wrote the stamp, so a wait inside it
makes the stamp look ahead, which STAMP_FUTURE_TOLERANCE and the cap at the window absorb.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import (
    ColumnElement,
    Integer,
    SQLColumnExpression,
    case,
    delete,
    func,
    literal,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.clock import utc_now
from benchpress_api.errors import NotAuthenticated
from benchpress_api.models import UserSession
from benchpress_api.settings import Settings


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


# How far in the future a stamp may lie and still be trusted. A stamp is written with
# statement_timestamp() and read against now() of a later transaction, so it is in the
# past unless the transaction reading it started before the write (accept-new answers
# from the transaction that waited on locks before inserting the session) or the
# database clock stepped back. Beyond this, the stamp proves nothing: fail closed.
STAMP_FUTURE_TOLERANCE = timedelta(seconds=10)


def reauthentication_remaining(
    reauthenticated_at: SQLColumnExpression[datetime],
    window: timedelta,
    *,
    checked_at: datetime | None = None,
) -> ColumnElement[int]:
    """Whole seconds left in the re-authentication window by database time: between 0
    and the window; 0 means a password entry is needed now, also for a NULL stamp and
    for a stamp more than STAMP_FUTURE_TOLERANCE in the future."""
    reference = func.now() if checked_at is None else literal(checked_at)
    left = func.extract("epoch", reauthenticated_at + literal(window) - reference)
    # Postgres GREATEST and LEAST ignore NULL arguments, so a NULL stamp gives 0 (tested).
    shown = func.least(int(window.total_seconds()), func.greatest(0, func.floor(left)))
    untrusted = reauthenticated_at > reference + literal(STAMP_FUTURE_TOLERANCE)
    return case((untrusted, 0), else_=shown).cast(Integer)


async def reauthentication_remaining_for(
    db: AsyncSession, session_id: uuid.UUID, window: timedelta
) -> int:
    """Seconds left for a session this transaction just created or stamped."""
    expression = reauthentication_remaining(UserSession.reauthenticated_at, window)
    return (await db.execute(select(expression).where(UserSession.id == session_id))).scalar_one()


@dataclass(frozen=True, slots=True)
class ResolvedSession:
    session: UserSession
    reauthentication_remaining_seconds: int


@dataclass(frozen=True, slots=True)
class CreatedSession:
    token: str  # goes into the cookie, never stored
    # Do not read session.reauthenticated_at: it was set to a SQL expression, so the ORM
    # expires it on flush (checked on Postgres), and reading it in async code raises
    # MissingGreenlet. Use reauthentication_remaining_for (security review of PR #15, 4).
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
        reauthenticated_at=func.statement_timestamp(),
        user_agent=user_agent,
        ip=ip,
    )
    db.add(row)
    await db.flush()
    return CreatedSession(token=token, session=row)


async def resolve(
    db: AsyncSession, token: str, *, now: datetime, settings: Settings
) -> ResolvedSession | None:
    """The live session for a cookie token, or None if unknown, expired or revoked.

    The re-authentication time left is computed in the same SELECT, by database time.
    Refreshes last_seen_at at most once per `session_touch_interval`.
    """
    remaining = reauthentication_remaining(
        UserSession.reauthenticated_at, settings.reauthentication_window
    )
    found = (
        await db.execute(
            select(UserSession, remaining).where(
                UserSession.token_hash == hash_token(token),
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
                UserSession.last_seen_at > now - settings.session_idle_timeout,
            )
        )
    ).first()
    if found is None:
        return None
    row, seconds = found
    if now - row.last_seen_at >= settings.session_touch_interval:
        row.last_seen_at = now
        await db.flush()
    return ResolvedSession(session=row, reauthentication_remaining_seconds=seconds)


async def lock_authenticated_session(
    db: AsyncSession, session_id: uuid.UUID, user_id: uuid.UUID, token: str
) -> None:
    """Serialize a sensitive write with revocation or logout for this exact session."""
    found = await db.scalar(
        select(UserSession.id)
        .where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.token_hash == hash_token(token),
            UserSession.revoked_at.is_(None),
        )
        .with_for_update()
    )
    if found is None:
        raise NotAuthenticated


async def recheck_authentication(
    db: AsyncSession,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    token: str,
    settings: Settings,
    *,
    checked_at: datetime | None = None,
) -> int:
    """Recheck the original live session without touching its idle timestamp."""
    now = utc_now()
    remaining = await db.scalar(
        select(
            reauthentication_remaining(
                UserSession.reauthenticated_at,
                settings.reauthentication_window,
                checked_at=checked_at,
            )
        ).where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.token_hash == hash_token(token),
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            UserSession.last_seen_at > now - settings.session_idle_timeout,
        )
    )
    if remaining is None:
        raise NotAuthenticated
    return remaining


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


async def mark_reauthenticated(db: AsyncSession, session_id: uuid.UUID) -> None:
    """The password was just entered: the stamp is the database time of this statement."""
    await db.execute(
        update(UserSession)
        .where(UserSession.id == session_id)
        .values(reauthenticated_at=func.statement_timestamp())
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
