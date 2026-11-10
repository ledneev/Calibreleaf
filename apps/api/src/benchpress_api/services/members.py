"""Role changes, removal and leaving (ADR-0004, "Защита последнего owner от гонки").

Every change to members of an organization runs the same way, in one transaction:
1. check permissions with the roles as the request saw them (plain 403s, before locking);
2. lock the organization row (`SELECT ... FOR UPDATE`): changes are strictly serial;
3. read both roles again under the lock;
4. refuse with `LastOwner` if no owner would remain;
5. check permissions again with the fresh roles (the actor may have been demoted while
   waiting for the lock), then change.

Of two owners demoting each other at once, the second passes step 1 and gets
`last_owner` at step 4, as the ADR's race test requires.

Who may do what (decision 5 of the invitations step in the stage plan): an owner anything;
an admin changes member <-> admin and removes members and admins, but never touches an
owner or grants owner. Nobody changes or removes themselves here; leaving is `leave`.

An invitation must not outlive its inviter's right to grant it: when a member is demoted,
removed or leaves, their pending invitations above their new role (all, if they are no
longer a member) are revoked in the same transaction.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.clock import utc_now
from benchpress_api.errors import Forbidden, LastOwner, NotFound
from benchpress_api.repositories import invitations, memberships, organizations
from benchpress_api.tenancy import OrgContext, Role


@dataclass(frozen=True, slots=True)
class _Roles:
    actor: Role
    target: Role


async def _check_then_lock(
    db: AsyncSession, ctx: OrgContext, user_id: uuid.UUID, new_role: Role | None
) -> _Roles:
    """Steps 1-3: returns the roles read under the lock."""
    if user_id == ctx.user_id:
        raise Forbidden  # yourself: use leave, which keeps the last-owner rule
    target = await memberships.role_of(db, ctx, user_id)
    if target is None:
        raise NotFound
    _check_permission(_Roles(actor=ctx.role, target=target), new_role)
    await organizations.lock(db, ctx)
    target = await memberships.role_of(db, ctx, user_id)
    actor = await memberships.role_of(db, ctx, ctx.user_id)
    if target is None or actor is None:
        raise NotFound
    return _Roles(actor=actor, target=target)


async def _ensure_an_owner_remains(db: AsyncSession, ctx: OrgContext, losing_owner: bool) -> None:
    if losing_owner and await memberships.count_owners(db, ctx) <= 1:
        raise LastOwner


async def _revoke_invitations_above(
    db: AsyncSession, ctx: OrgContext, user_id: uuid.UUID, role: Role | None
) -> None:
    """`role` None: no longer a member, so every role is above it."""
    above = [r.value for r in Role if role is None or r.rank > role.rank]
    await invitations.revoke_pending_by_inviter(db, ctx, user_id, above, utc_now())


def _check_permission(roles: _Roles, new_role: Role | None) -> None:
    if not roles.actor.at_least(Role.ADMIN):
        raise Forbidden
    if roles.target is Role.OWNER and roles.actor is not Role.OWNER:
        raise Forbidden
    if new_role is not None and not roles.actor.at_least(new_role):
        raise Forbidden  # nobody grants a role above their own


async def change_role(db: AsyncSession, ctx: OrgContext, user_id: uuid.UUID, role: Role) -> None:
    roles = await _check_then_lock(db, ctx, user_id, role)
    await _ensure_an_owner_remains(
        db, ctx, losing_owner=roles.target is Role.OWNER and role is not Role.OWNER
    )
    _check_permission(roles, role)
    await memberships.set_role(db, ctx, user_id, role)
    await _revoke_invitations_above(db, ctx, user_id, role)


async def remove(db: AsyncSession, ctx: OrgContext, user_id: uuid.UUID) -> None:
    roles = await _check_then_lock(db, ctx, user_id, None)
    await _ensure_an_owner_remains(db, ctx, losing_owner=roles.target is Role.OWNER)
    _check_permission(roles, None)
    await memberships.remove(db, ctx, user_id)
    await _revoke_invitations_above(db, ctx, user_id, None)


async def leave(db: AsyncSession, ctx: OrgContext) -> None:
    await organizations.lock(db, ctx)
    role = await memberships.role_of(db, ctx, ctx.user_id)  # again, after the lock
    if role is None:
        raise NotFound
    await _ensure_an_owner_remains(db, ctx, losing_owner=role is Role.OWNER)
    await memberships.remove(db, ctx, ctx.user_id)
    await _revoke_invitations_above(db, ctx, ctx.user_id, None)
