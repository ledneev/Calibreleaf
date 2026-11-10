"""Invitations: managed inside an organization by its owners and admins."""

import uuid
from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel

from benchpress_api.auth import CsrfProtectedSession, SettingsDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.models import Invitation
from benchpress_api.org_access import AdminContext
from benchpress_api.services import invitations
from benchpress_api.services.invitations import InvitationStatus
from benchpress_api.tenancy import Role
from benchpress_api.validation import Email

router = APIRouter(prefix="/api/orgs/{org_id}/invitations", tags=["invitations"])


class InvitationIn(BaseModel):
    email: Email
    role: Role


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: Role
    status: InvitationStatus
    invited_by: uuid.UUID | None
    created_at: datetime
    expires_at: datetime


class CreatedInvitationOut(BaseModel):
    invitation: InvitationOut
    # Contains the token. Returned only here, once: it cannot be shown again.
    link: str


def _out(invitation: Invitation, now: datetime) -> InvitationOut:
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=Role(invitation.role),
        status=invitations.status_of(invitation, now),
        invited_by=invitation.invited_by,
        created_at=invitation.created_at,
        expires_at=invitation.expires_at,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_invitation(
    body: InvitationIn,
    ctx: AdminContext,
    _csrf: CsrfProtectedSession,
    db: DbSession,
    settings: SettingsDep,
) -> CreatedInvitationOut:
    now = utc_now()
    created = await invitations.create(
        db, ctx, email=body.email, role=body.role, now=now, settings=settings
    )
    return CreatedInvitationOut(
        invitation=_out(created.invitation, now),
        link=invitations.invite_link(settings, created.token),
    )


@router.get("")
async def list_invitations(
    ctx: AdminContext, db: DbSession, settings: SettingsDep
) -> list[InvitationOut]:
    now = utc_now()
    found = await invitations.list_recent(db, ctx, now=now, settings=settings)
    return [_out(i, now) for i in found]


@router.delete("/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    invitation_id: uuid.UUID, ctx: AdminContext, _csrf: CsrfProtectedSession, db: DbSession
) -> None:
    await invitations.revoke(db, ctx, invitation_id, now=utc_now())
