import uuid

from fastapi import APIRouter
from pydantic import BaseModel

from benchpress_api.auth import CurrentSessionDep
from benchpress_api.db import DbSession
from benchpress_api.org_access import MemberContext
from benchpress_api.repositories import organizations
from benchpress_api.tenancy import Role

router = APIRouter(prefix="/api/orgs", tags=["organizations"])


class MyOrganization(BaseModel):
    id: uuid.UUID
    name: str
    role: Role


@router.get("")
async def list_my_organizations(current: CurrentSessionDep, db: DbSession) -> list[MyOrganization]:
    """The signed-in user's organizations; works without an organization context."""
    orgs = await organizations.list_for_user(db, current.user)
    return [MyOrganization(id=o.id, name=o.name, role=o.role) for o in orgs]


@router.get("/{org_id}")
async def get_organization(ctx: MemberContext, db: DbSession) -> MyOrganization:
    org = await organizations.get(db, ctx)
    return MyOrganization(id=org.id, name=org.name, role=ctx.role)
