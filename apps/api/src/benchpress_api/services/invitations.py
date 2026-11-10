"""Invitations (ADR-0004, "Регистрация: только по приглашениям").

The token is `secrets.token_urlsafe(32)`; only its SHA-256 is stored, and the link with
the token is returned once, in the response to its creation.
"""

import enum
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.errors import AlreadyMember, Forbidden, NotFound
from benchpress_api.models import Invitation, Organization
from benchpress_api.repositories import invitations
from benchpress_api.services.sessions import hash_token
from benchpress_api.settings import Settings
from benchpress_api.tenancy import (
    OrgContext,
    Role,
    enter_invite_token_context,
    enter_invited_org_context,
)


class InvitationStatus(enum.StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"


def status_of(invitation: Invitation, now: datetime) -> InvitationStatus:
    if invitation.accepted_at is not None:
        return InvitationStatus.ACCEPTED
    if invitation.revoked_at is not None:
        return InvitationStatus.REVOKED
    if invitation.expires_at <= now:
        return InvitationStatus.EXPIRED
    return InvitationStatus.PENDING


@dataclass(frozen=True, slots=True)
class CreatedInvitation:
    token: str  # goes into the link only, never stored
    invitation: Invitation


def invite_link(settings: Settings, token: str) -> str:
    # In the fragment: never sent to the server, so not in proxy logs or Referer.
    return f"{settings.allowed_origin}/invite#token={token}"


def _check_can_grant(ctx: OrgContext, role: Role) -> None:
    """Nobody grants a role above their own: an admin cannot invite an owner."""
    if not ctx.role.at_least(role):
        raise Forbidden


async def create(
    db: AsyncSession, ctx: OrgContext, *, email: str, role: Role, now: datetime, settings: Settings
) -> CreatedInvitation:
    """`email` is normalized by the caller (validation.Email).

    A new invitation for the same e-mail revokes the pending one: its link cannot be
    shown again, so the inviter has no other way to replace it.
    """
    _check_can_grant(ctx, role)
    if await invitations.is_member_email(db, ctx, email):
        raise AlreadyMember
    await invitations.revoke_pending_for_email(db, ctx, email, now)
    token = secrets.token_urlsafe(32)
    invitation = Invitation(
        id=uuid.uuid4(),
        org_id=ctx.org_id,
        email=email,
        role=role.value,
        token_hash=hash_token(token),
        invited_by=ctx.user_id,
        created_at=now,
        expires_at=now + settings.invitation_ttl,
    )
    db.add(invitation)
    await db.flush()
    return CreatedInvitation(token=token, invitation=invitation)


async def list_recent(
    db: AsyncSession, ctx: OrgContext, *, now: datetime, settings: Settings
) -> list[Invitation]:
    """Pending ones, plus revoked or expired within the last invitation lifetime."""
    return await invitations.list_recent(db, ctx, history=now - settings.invitation_ttl)


async def revoke(
    db: AsyncSession, ctx: OrgContext, invitation_id: uuid.UUID, *, now: datetime
) -> None:
    """Only a pending invitation can be revoked; anything else is NotFound."""
    invitation = await invitations.get_pending(db, ctx, invitation_id, now)
    if invitation is None:
        raise NotFound
    _check_can_grant(ctx, Role(invitation.role))
    invitation.revoked_at = now


async def open_by_token(db: AsyncSession, token: str, *, now: datetime) -> Invitation:
    """Find a pending invitation by its token and enter its organization's context.

    Steps 1-3 of ADR-0004 "Принятие приглашения под RLS". Unknown, expired, revoked and
    used tokens are the same NotFound.
    """
    token_hash = hash_token(token)
    await enter_invite_token_context(db, token_hash)
    invitation = await invitations.get_pending_by_token(db, token_hash, now)
    if invitation is None:
        raise NotFound
    await enter_invited_org_context(db, invitation)
    return invitation


@dataclass(frozen=True, slots=True)
class Preview:
    organization: Organization
    invitation: Invitation


async def preview(db: AsyncSession, token: str, *, now: datetime) -> Preview:
    """What the invitee sees before accepting: organization, role and e-mail. Whether an
    account with that e-mail exists is not revealed (decision R8)."""
    invitation = await open_by_token(db, token, now=now)
    organization = await db.get(Organization, invitation.org_id)
    if organization is None:  # deleted meanwhile
        raise NotFound
    return Preview(organization=organization, invitation=invitation)
