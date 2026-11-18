"""Invitations of one organization. Every function takes the `OrgContext` it works in."""

import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models import Invitation, Membership, User
from benchpress_api.tenancy import OrgContext


def _pending(now: datetime) -> ColumnElement[bool]:
    return (
        Invitation.accepted_at.is_(None)
        & Invitation.revoked_at.is_(None)
        & (Invitation.expires_at > now)
    )


async def is_member_email(db: AsyncSession, ctx: OrgContext, email: str) -> bool:
    found = await db.scalar(
        select(Membership.user_id)
        .join(User, User.id == Membership.user_id)
        .where(Membership.org_id == ctx.org_id, User.email == email)
    )
    return found is not None


async def pending_roles_for_email(
    db: AsyncSession, ctx: OrgContext, email: str, now: datetime
) -> list[str]:
    rows = await db.scalars(
        select(Invitation.role).where(
            Invitation.org_id == ctx.org_id, Invitation.email == email, _pending(now)
        )
    )
    return list(rows.all())


async def revoke_pending_for_email(
    db: AsyncSession, ctx: OrgContext, email: str, now: datetime
) -> None:
    await db.execute(
        update(Invitation)
        .where(Invitation.org_id == ctx.org_id, Invitation.email == email, _pending(now))
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )


async def revoke_pending_by_inviter(
    db: AsyncSession, ctx: OrgContext, inviter: uuid.UUID, roles: list[str], now: datetime
) -> None:
    """Revoke the pending invitations `inviter` created with one of `roles`."""
    if not roles:
        return
    await db.execute(
        update(Invitation)
        .where(
            Invitation.org_id == ctx.org_id,
            Invitation.invited_by == inviter,
            Invitation.role.in_(roles),
            _pending(now),
        )
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )


async def list_recent(db: AsyncSession, ctx: OrgContext, history: datetime) -> list[Invitation]:
    """Not accepted, and pending or ended (revoked / expired) after `history`."""
    ended_at = func.coalesce(Invitation.revoked_at, Invitation.expires_at)
    rows = await db.scalars(
        select(Invitation)
        .where(
            Invitation.org_id == ctx.org_id,
            Invitation.accepted_at.is_(None),
            ended_at > history,
        )
        .order_by(Invitation.created_at.desc(), Invitation.id)
    )
    return list(rows.all())


async def get_pending(
    db: AsyncSession, ctx: OrgContext, invitation_id: uuid.UUID, now: datetime
) -> Invitation | None:
    return await db.scalar(
        select(Invitation).where(
            Invitation.org_id == ctx.org_id, Invitation.id == invitation_id, _pending(now)
        )
    )


# Acceptance runs before the user is a member, so these take the invitation found by its
# token (and its organization context) instead of an OrgContext.


async def is_member(db: AsyncSession, invitation: Invitation, user_id: uuid.UUID) -> bool:
    found = await db.scalar(
        select(Membership.user_id).where(
            Membership.org_id == invitation.org_id, Membership.user_id == user_id
        )
    )
    return found is not None


async def count_email_mismatch(
    db: AsyncSession, invitation: Invitation, now: datetime, limit: int
) -> bool:
    """One wrong e-mail for a pending invitation, in one conditional UPDATE: the count and
    the revocation at `limit` cannot be lost or skipped by concurrent requests (the
    right-hand side reads the row's old value under its lock). False when it is no longer
    pending (revoked, accepted, expired): the caller answers as for an unknown token."""
    result = await db.execute(
        update(Invitation)
        .where(
            Invitation.org_id == invitation.org_id,
            Invitation.id == invitation.id,
            _pending(now),
        )
        .values(
            email_mismatches=Invitation.email_mismatches + 1,
            revoked_at=case(
                (Invitation.email_mismatches + 1 >= limit, now), else_=Invitation.revoked_at
            ),
        )
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1  # type: ignore[attr-defined]


async def mark_accepted(db: AsyncSession, invitation: Invitation, now: datetime) -> bool:
    """The conditional UPDATE of ADR-0004 step 4: single use is its atomicity. A concurrent
    acceptance waits for the row lock, then sees accepted_at set and updates nothing."""
    result = await db.execute(
        update(Invitation)
        .where(
            Invitation.org_id == invitation.org_id,
            Invitation.id == invitation.id,
            _pending(now),
        )
        .values(accepted_at=now)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1  # type: ignore[attr-defined]
