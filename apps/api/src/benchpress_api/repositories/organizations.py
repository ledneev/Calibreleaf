import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models import Membership, Organization
from benchpress_api.tenancy import OrgContext, Role, TenantContextMissing, UserContext


@dataclass(frozen=True, slots=True)
class OrganizationWithRole:
    id: uuid.UUID
    name: str
    role: Role


async def list_for_user(session: AsyncSession, user: UserContext) -> list[OrganizationWithRole]:
    """The user's organizations ("my organizations"), without an organization context."""
    rows = await session.execute(
        select(Organization.id, Organization.name, Membership.role)
        .join(Membership, Membership.org_id == Organization.id)
        .where(Membership.user_id == user.user_id)
        .order_by(Organization.name, Organization.id)
    )
    return [OrganizationWithRole(id=r.id, name=r.name, role=Role(r.role)) for r in rows]


async def get(session: AsyncSession, ctx: OrgContext) -> Organization:
    org = await session.scalar(select(Organization).where(Organization.id == ctx.org_id))
    if org is None:
        raise TenantContextMissing(f"organization {ctx.org_id} not visible in its own context")
    return org


async def lock(session: AsyncSession, ctx: OrgContext) -> None:
    """Lock the organization row, serializing membership changes (ADR-0004, last owner).

    Rows that fail the UPDATE policy are silently dropped from SELECT ... FOR UPDATE,
    so zero rows means a missing context, never "nothing to lock".
    """
    locked = await session.scalar(
        select(Organization.id).where(Organization.id == ctx.org_id).with_for_update()
    )
    if locked is None:
        raise TenantContextMissing(f"organization {ctx.org_id} could not be locked")
