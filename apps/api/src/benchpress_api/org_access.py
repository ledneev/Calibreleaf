"""HTTP side of tenant access: `/api/orgs/{org_id}/...` routes get an `OrgContext`.

The dependency checks membership and role before any business logic and sets
`app.org_id` for the request transaction (ADR-0004, "Слой приложения").
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends

from benchpress_api.auth import CurrentSessionDep
from benchpress_api.db import DbSession
from benchpress_api.errors import Forbidden
from benchpress_api.tenancy import OrgContext, Role, enter_org_context

# Every dependency built by require_member, so the route-table test can recognise them.
MEMBERSHIP_CHECKS: set[Callable[..., Awaitable[OrgContext]]] = set()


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


MemberContext = Annotated[OrgContext, Depends(require_member(Role.MEMBER))]
AdminContext = Annotated[OrgContext, Depends(require_member(Role.ADMIN))]
OwnerContext = Annotated[OrgContext, Depends(require_member(Role.OWNER))]
