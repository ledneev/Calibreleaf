"""Members of an organization: list, role change, removal, leaving."""

import uuid
from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel

from benchpress_api.auth import CsrfProtectedSession, RecentlyAuthenticatedSession
from benchpress_api.db import DbSession
from benchpress_api.org_access import AdminContext, MemberContext
from benchpress_api.repositories import memberships
from benchpress_api.services import members
from benchpress_api.tenancy import Role

router = APIRouter(prefix="/api/orgs/{org_id}", tags=["members"])


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    role: Role
    joined_at: datetime


class RoleIn(BaseModel):
    role: Role


@router.get("/members")
async def list_members(ctx: MemberContext, db: DbSession) -> list[MemberOut]:
    return [
        MemberOut(user_id=m.user_id, email=m.email, role=m.role, joined_at=m.joined_at)
        for m in await memberships.list_members(db, ctx)
    ]


@router.patch("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def change_member_role(
    user_id: uuid.UUID,
    body: RoleIn,
    ctx: AdminContext,
    _reauth: RecentlyAuthenticatedSession,
    db: DbSession,
) -> None:
    """Sensitive: needs a password entered within the re-authentication window."""
    await members.change_role(db, ctx, user_id, body.role)


@router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    user_id: uuid.UUID, ctx: AdminContext, _reauth: RecentlyAuthenticatedSession, db: DbSession
) -> None:
    """Sensitive: needs a password entered within the re-authentication window."""
    await members.remove(db, ctx, user_id)


@router.post("/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_organization(
    ctx: MemberContext, _csrf: CsrfProtectedSession, db: DbSession
) -> None:
    """The last owner cannot leave (409 last_owner): hand ownership over first."""
    await members.leave(db, ctx)
