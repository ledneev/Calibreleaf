"""Invitations (ADR-0004, "Регистрация: только по приглашениям").

The token is `secrets.token_urlsafe(32)`; only its SHA-256 is stored, and the link with
the token is returned once, in the response to its creation.
"""

import enum
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.db import violated_constraint
from benchpress_api.errors import (
    AlreadyMember,
    EmailTaken,
    Forbidden,
    InvitationEmailMismatch,
    NotFound,
)
from benchpress_api.models import Invitation, Membership, Organization, User
from benchpress_api.repositories import invitations, users
from benchpress_api.services.sessions import hash_token
from benchpress_api.settings import Settings
from benchpress_api.tenancy import (
    OrgContext,
    Role,
    UserContext,
    enter_invitation_context,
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
    db: AsyncSession, ctx: OrgContext, *, email: str, now: datetime, settings: Settings
) -> CreatedInvitation:
    """`email` is normalized by the caller (validation.Email). The invitation grants the
    member role only: a link that grants admin or owner would hand that role to whoever
    holds it (ADR-0004); higher roles come from a role change after joining.

    A new invitation for the same e-mail revokes the pending one: its link cannot be
    shown again, so the inviter has no other way to replace it. Replacing counts as
    revoking, so it needs the same right: an admin cannot replace an owner invitation
    (such rows exist only from before member-only invitations).
    """
    if await invitations.is_member_email(db, ctx, email):
        raise AlreadyMember
    for pending_role in await invitations.pending_roles_for_email(db, ctx, email, now):
        _check_can_grant(ctx, Role(pending_role))
    await invitations.revoke_pending_for_email(db, ctx, email, now)
    token = secrets.token_urlsafe(32)
    invitation = Invitation(
        id=uuid.uuid4(),
        org_id=ctx.org_id,
        email=email,
        role=Role.MEMBER.value,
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
    invitation = await enter_invitation_context(db, hash_token(token), now)
    if invitation is None:
        raise NotFound
    return invitation


def masked_email(email: str) -> str:
    """`ann@example.com` -> `a•••@example.com`: enough for the invitee to recognize the
    address, not enough for someone else holding the link to learn it (ADR-0004). The domain
    stays whole; a one-letter local part is shown whole (accepted). Guessing the rest is
    bounded by the mismatch limit."""
    local, _, domain = email.rpartition("@")
    return f"{local[:1]}•••@{domain}"


@dataclass(frozen=True, slots=True)
class Preview:
    organization: Organization
    invitation: Invitation


async def preview(db: AsyncSession, token: str, *, now: datetime) -> Preview:
    """What the invitee sees before accepting: organization, role and the e-mail (masked by
    the router). Whether an account with that e-mail exists is not revealed (decision R8)."""
    invitation = await open_by_token(db, token, now=now)
    organization = await db.get(Organization, invitation.org_id)
    if organization is None:  # deleted meanwhile
        raise NotFound
    return Preview(organization=organization, invitation=invitation)


def _check_email(invitation: Invitation, email: str) -> None:
    if users.normalize_email(email) != invitation.email:
        raise InvitationEmailMismatch


async def _consume(
    db: AsyncSession, invitation: Invitation, user_id: uuid.UUID, now: datetime
) -> None:
    """Mark the invitation used, then add the membership (ADR-0004 steps 4-5).

    The membership is always `member`, whatever the row says: an admin or owner invitation
    created before member-only invitations grants nothing more (security review LOW-1).
    """
    if not await invitations.mark_accepted(db, invitation, now):
        raise NotFound  # used or revoked by a concurrent request
    db.add(Membership(org_id=invitation.org_id, user_id=user_id, role=Role.MEMBER.value))
    try:
        await db.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == "pk_memberships":
            raise AlreadyMember from None
        raise


async def check_new_account(
    sessions: async_sessionmaker[AsyncSession],
    token: str,
    email: str,
    *,
    now: datetime,
    max_email_mismatches: int,
) -> None:
    """Fail fast, before the password is hashed: token, e-mail match, e-mail not taken.

    Its own short transaction, so no pooled connection is held while hashing. The
    request transaction checks everything again; this only saves the hashing work.

    A wrong e-mail is counted here and committed before the 409, so the invited e-mail
    cannot be guessed through the link: the `max_email_mismatches`-th wrong one revokes the
    invitation (ADR-0004). Only this path counts: a signed-in account's e-mail cannot be
    chosen, so `accept` cannot be used to guess.
    """
    mismatch = False
    async with sessions() as db, db.begin():
        invitation = await open_by_token(db, token, now=now)
        if users.normalize_email(email) != invitation.email:
            if not await invitations.count_email_mismatch(
                db, invitation, now, max_email_mismatches
            ):
                raise NotFound  # revoked or used meanwhile
            mismatch = True
        elif await users.get_by_email(db, email) is not None:
            raise EmailTaken
    if mismatch:  # after the commit: the count stays
        raise InvitationEmailMismatch


async def accept_new_account(
    db: AsyncSession, token: str, *, email: str, password_hash: str, now: datetime
) -> uuid.UUID:
    """Create the user and the membership in the request transaction; returns the user id.

    An existing account must sign in and use `accept_existing` instead (EmailTaken):
    only the token holder learns that the invited e-mail has an account (decision R8).
    """
    invitation = await open_by_token(db, token, now=now)
    _check_email(invitation, email)
    user_id = uuid.uuid4()
    db.add(User(id=user_id, email=invitation.email, password_hash=password_hash))
    try:
        await db.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == "uq_users_email":
            raise EmailTaken from None
        raise
    await _consume(db, invitation, user_id, now)
    return user_id


async def accept_existing(
    db: AsyncSession, token: str, user: UserContext, *, now: datetime
) -> Organization:
    """The signed-in user accepts; the session's e-mail must be the invited one.

    A mismatch or an existing membership does not use the invitation up.
    """
    invitation = await open_by_token(db, token, now=now)
    account = await users.get(db, user.user_id)
    if account is None:
        raise NotFound
    _check_email(invitation, account.email)
    if await invitations.is_member(db, invitation, user.user_id):
        raise AlreadyMember
    await _consume(db, invitation, user.user_id, now)
    organization = await db.get(Organization, invitation.org_id)
    if organization is None:
        raise NotFound
    return organization
