"""HTTP side of tenant access: `/api/orgs/{org_id}/...` routes get an `OrgContext`.

The dependency checks membership and role before any business logic and sets
`app.org_id` for the request transaction (ADR-0004, "Слой приложения").
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.auth import CurrentSessionDep, SessionFactoryDep
from benchpress_api.db import DbSession
from benchpress_api.errors import Forbidden
from benchpress_api.tenancy import (
    OrgContext,
    Role,
    UserContext,
    enter_org_context,
    enter_user_context,
)

# Every membership-checking dependency, so the route-table test can recognise them.
MEMBERSHIP_CHECKS: set[Callable[..., Awaitable[object]]] = set()
# The pre-checks among them, with their role: their routes must call `enter_checked` with
# that role before tenant data (tests/test_org_access.py checks every such route's code).
PRECHECKS: dict[Callable[..., Awaitable[object]], Role] = {}


async def enter_checked(
    db: AsyncSession, user: UserContext, org_id: uuid.UUID, min_role: Role
) -> OrgContext:
    """Membership and role, again, in the request transaction, and `app.org_id` set.

    The second half of `precheck_member`: the role is checked here too, so a demotion
    while the route waited on the client is caught (third security review of PR #12, L3).
    """
    ctx = await enter_org_context(db, user, org_id)  # NotFound for non-members
    if not ctx.role.at_least(min_role):
        raise Forbidden
    return ctx


def require_member(
    min_role: Role = Role.MEMBER,
) -> Callable[[uuid.UUID, CurrentSessionDep, DbSession], Awaitable[OrgContext]]:
    async def dependency(
        org_id: uuid.UUID, current: CurrentSessionDep, db: DbSession
    ) -> OrgContext:
        # Non-members get 404 from enter_org_context, so org ids cannot be probed.
        ctx = await enter_org_context(db, current.user, org_id)
        if not ctx.role.at_least(min_role):
            raise Forbidden
        return ctx

    dependency.__name__ = f"require_{min_role.value}"
    MEMBERSHIP_CHECKS.add(dependency)
    return dependency


def precheck_member(
    min_role: Role = Role.MEMBER,
) -> Callable[[uuid.UUID, CurrentSessionDep, SessionFactoryDep], Awaitable[None]]:
    """Membership and role checked in a short transaction of its own; the request
    transaction is left untouched and holds no pooled connection.

    For routes that wait on the client after the check (a large upload): they must call
    `enter_checked` with the same role on the request session before touching tenant data,
    which checks membership and role again and sets `app.org_id`. Returns nothing on
    purpose, so there is no OrgContext to use without that second check.
    """

    async def dependency(
        org_id: uuid.UUID, current: CurrentSessionDep, factory: SessionFactoryDep
    ) -> None:
        async with factory() as s, s.begin():
            user = await enter_user_context(s, current.user.user_id)
            ctx = await enter_org_context(s, user, org_id)  # NotFound for non-members
        if not ctx.role.at_least(min_role):
            raise Forbidden

    dependency.__name__ = f"precheck_{min_role.value}"
    MEMBERSHIP_CHECKS.add(dependency)
    PRECHECKS[dependency] = min_role
    return dependency


MemberContext = Annotated[OrgContext, Depends(require_member(Role.MEMBER))]
AdminContext = Annotated[OrgContext, Depends(require_member(Role.ADMIN))]
OwnerContext = Annotated[OrgContext, Depends(require_member(Role.OWNER))]
MemberPrecheck = Annotated[None, Depends(precheck_member(Role.MEMBER))]
AdminPrecheck = Annotated[None, Depends(precheck_member(Role.ADMIN))]
