"""Members of one organization. Every function takes the `OrgContext` it works in."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models import Membership, User
from benchpress_api.tenancy import OrgContext, Role


@dataclass(frozen=True, slots=True)
class Member:
    user_id: uuid.UUID
    email: str
    role: Role
    joined_at: datetime


async def list_members(db: AsyncSession, ctx: OrgContext) -> list[Member]:
    rows = await db.execute(
        select(Membership.user_id, User.email, Membership.role, Membership.created_at)
        .join(User, User.id == Membership.user_id)
        .where(Membership.org_id == ctx.org_id)
        .order_by(Membership.created_at, User.email)
    )
    return [Member(user_id=u, email=e, role=Role(r), joined_at=c) for u, e, r, c in rows.all()]


async def role_of(db: AsyncSession, ctx: OrgContext, user_id: uuid.UUID) -> Role | None:
    role = await db.scalar(
        select(Membership.role).where(
            Membership.org_id == ctx.org_id, Membership.user_id == user_id
        )
    )
    return Role(role) if role is not None else None


async def count_owners(db: AsyncSession, ctx: OrgContext) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(Membership)
        .where(Membership.org_id == ctx.org_id, Membership.role == Role.OWNER.value)
    )
    return count or 0


async def set_role(db: AsyncSession, ctx: OrgContext, user_id: uuid.UUID, role: Role) -> None:
    await db.execute(
        update(Membership)
        .where(Membership.org_id == ctx.org_id, Membership.user_id == user_id)
        .values(role=role.value)
        .execution_options(synchronize_session=False)
    )


async def remove(db: AsyncSession, ctx: OrgContext, user_id: uuid.UUID) -> None:
    await db.execute(
        delete(Membership)
        .where(Membership.org_id == ctx.org_id, Membership.user_id == user_id)
        .execution_options(synchronize_session=False)
    )
