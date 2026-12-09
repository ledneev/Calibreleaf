import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.auth import CurrentSession, RecentlyAuthenticatedSession, get_settings
from benchpress_api.db import DbSession, lock_org
from benchpress_api.errors import ReauthenticationRequired
from benchpress_api.org_access import AdminContext, MemberContext, enter_checked
from benchpress_api.repositories import organizations
from benchpress_api.services import budget, sessions
from benchpress_api.tenancy import OrgContext, Role

router = APIRouter(prefix="/api/orgs/{org_id}/budget", tags=["budget"])


async def lock_writer(
    db: AsyncSession,
    request: Request,
    current: CurrentSession,
    ctx: OrgContext,
    role: Role = Role.MEMBER,
) -> OrgContext:
    await lock_org(db, ctx.org_id)
    await organizations.lock(db, ctx)
    fresh = await enter_checked(db, current.user, ctx.org_id, role)
    token = request.cookies[get_settings(request).session_cookie_name]
    await sessions.lock_authenticated_session(db, current.id, ctx.user_id, token)
    return fresh


async def check_session(
    db: AsyncSession, request: Request, current: CurrentSession, *, recent: bool = False
) -> None:
    settings = get_settings(request)
    now = (await db.execute(select(func.clock_timestamp()))).scalar_one()
    left = await sessions.recheck_authentication(
        db,
        current.id,
        current.user.user_id,
        request.cookies[settings.session_cookie_name],
        settings,
        checked_at=now,
    )
    if recent and left <= 0:
        raise ReauthenticationRequired


class PoolSet(BaseModel):
    operation_id: uuid.UUID
    amount_usd: Annotated[
        str, Field(strict=True, max_length=25, pattern=r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,12})?$")
    ]


class PoolUpdated(BaseModel):
    operation_revision: int
    summary: budget.Summary


@router.get("")
async def get_budget(ctx: MemberContext, db: DbSession) -> budget.Summary:
    return await budget.summary(db, ctx.org_id)


@router.put("")
async def set_budget(
    body: PoolSet,
    request: Request,
    ctx: AdminContext,
    current: RecentlyAuthenticatedSession,
    db: DbSession,
) -> PoolUpdated:
    ctx = await lock_writer(db, request, current, ctx, Role.ADMIN)
    await budget.lock_pool(db, ctx.org_id, create=True)
    revision, result = await budget.set_pool(db, ctx, body.operation_id, Decimal(body.amount_usd))
    await check_session(db, request, current, recent=True)
    return PoolUpdated(operation_revision=revision, summary=result)
