"""Invitations: managed inside an organization by its owners and admins."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from benchpress_api.auth import (
    CsrfProtectedSession,
    HasherDep,
    InvitationHashingDep,
    RecentlyAuthenticatedSession,
    SessionFactoryDep,
    SettingsDep,
    client_ip,
)
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession, ReadOnlySession
from benchpress_api.models import Invitation
from benchpress_api.org_access import AdminContext
from benchpress_api.routers.auth import SessionOut, start_session
from benchpress_api.routers.limits import PasswordPolicy, password_policy
from benchpress_api.security.passwords import MAX_LENGTH, check_new_password
from benchpress_api.services import invitations
from benchpress_api.services.invitations import InvitationStatus
from benchpress_api.services.sessions import hash_token
from benchpress_api.tenancy import Role
from benchpress_api.validation import Email

router = APIRouter(prefix="/api/orgs/{org_id}/invitations", tags=["invitations"])
# For the invitee, who may have no account or session yet: the token is the credential.
public_router = APIRouter(prefix="/api/invitations", tags=["invitations"])


class InvitationIn(BaseModel):
    """An invitation always grants the member role; admins and owners are made by a role
    change after joining (ADR-0004). An unknown field is refused, so an old client that still
    sends `role` gets 422 instead of a member invitation it did not ask for."""

    model_config = ConfigDict(extra="forbid")

    email: Email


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
    _reauth: RecentlyAuthenticatedSession,
    db: DbSession,
    settings: SettingsDep,
) -> CreatedInvitationOut:
    """Sensitive, like a role change: an invitation grants its role to whoever holds the
    link, so a stolen session without the password must not be able to mint one."""
    now = utc_now()
    created = await invitations.create(db, ctx, email=body.email, now=now, settings=settings)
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


class TokenIn(BaseModel):
    # In the body, not the URL: URLs end up in logs and browser history.
    token: str = Field(min_length=1, max_length=128)


class InvitedOrganization(BaseModel):
    id: uuid.UUID
    name: str


class InvitationPreview(BaseModel):
    organization: InvitedOrganization
    role: Role
    email: str = Field(
        description="The invited e-mail, masked: its first character, then the domain "
        "(a•••@example.com). The invitee types the full address to accept."
    )
    # The same for every invitee, so it does not tell whether an account exists (R8);
    # the set-password form checks lengths before sending.
    password_policy: PasswordPolicy


@public_router.post("/preview")
async def preview_invitation(body: TokenIn, db: ReadOnlySession) -> InvitationPreview:
    """POST only to keep the token out of the URL; the transaction is READ ONLY."""
    found = await invitations.preview(db, body.token, now=utc_now())
    return InvitationPreview(
        organization=InvitedOrganization(id=found.organization.id, name=found.organization.name),
        role=Role(found.invitation.role),
        email=invitations.masked_email(found.invitation.email),
        password_policy=password_policy(),
    )


class AcceptNewAccountIn(TokenIn):
    # Typed by the invitee and checked against the invitation (ADR-0004, "Ограничение
    # привязки к e-mail"): protects against a wrong link or address, not more.
    email: Email
    password: str = Field(min_length=1, max_length=MAX_LENGTH)


class AcceptedOrganization(BaseModel):
    id: uuid.UUID
    name: str
    role: Role


@public_router.post("/accept-new")
async def accept_invitation_new_account(
    body: AcceptNewAccountIn,
    request: Request,
    response: Response,
    db: DbSession,
    factory: SessionFactoryDep,
    hasher: HasherDep,
    in_flight: InvitationHashingDep,
    settings: SettingsDep,
) -> SessionOut:
    """Create the account, join the organization and sign in, as login does.

    Order: password policy, a fast check of token and e-mail (no hashing for a bad
    token), hashing with no pooled connection held, then the request transaction.

    One hash per token at a time: a burst of requests with one valid token would
    otherwise run a hash each and fill the hashing slots shared with login. The others
    get 503 hashing_busy with Retry-After.
    """
    now = utc_now()
    check_new_password(body.password)
    with in_flight.hold(hash_token(body.token)):
        await invitations.check_new_account(
            factory,
            body.token,
            body.email,
            now=now,
            max_email_mismatches=settings.invitation_max_email_mismatches,
        )
        password_hash = await hasher.hash(body.password)
    user_id = await invitations.accept_new_account(
        db, body.token, email=body.email, password_hash=password_hash, now=now
    )
    return await start_session(db, request, response, settings, user_id, ip=client_ip(request))


@public_router.post("/accept")
async def accept_invitation(
    body: TokenIn, current: CsrfProtectedSession, db: DbSession
) -> AcceptedOrganization:
    """The signed-in user joins the organization of the invitation."""
    invitation, organization = await invitations.accept_existing(
        db, body.token, current.user, now=utc_now()
    )
    return AcceptedOrganization(
        id=organization.id, name=organization.name, role=Role(invitation.role)
    )
