"""Tenant context: who is acting and in which organization (ADR-0004, "Тенанты").

Two independent layers protect tenant data:
1. code: tenant-scoped repository functions take an `OrgContext` (or `UserContext`)
   argument and filter by it explicitly;
2. database: `app.org_id` / `app.user_id` are set for the current transaction and
   row-level security policies filter by them.

The context objects are obtained from the `enter_*` functions, which set the database
side at the same time, so holding a context means the policies see the same values.
"""

import enum
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import CONNECTED, PENDING_SETTINGS, SET_LOCAL
from benchpress_api.errors import NotFound
from benchpress_api.models import Invitation, Membership


class Role(enum.StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"

    @property
    def rank(self) -> int:
        return _RANK[self]

    def at_least(self, other: "Role") -> bool:
        return self.rank >= other.rank


_RANK = {Role.MEMBER: 0, Role.ADMIN: 1, Role.OWNER: 2}


@dataclass(frozen=True, slots=True)
class UserContext:
    user_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class OrgContext:
    org_id: uuid.UUID
    user_id: uuid.UUID
    role: Role


class TenantContextMissing(RuntimeError):
    """A query that must see a tenant row saw none: the context was not set. A bug, not a 404."""


async def _set_local(session: AsyncSession, name: str, value: str) -> None:
    # is_local => true: the value lives until the end of the current transaction only,
    # so it never leaks to the next user of a pooled connection.
    pending: dict[str, str] | None = session.info.get(PENDING_SETTINGS)
    if pending is not None and not session.info.get(CONNECTED):
        # Request session without a connection yet: applied when it takes one
        # (db._on_begin), so setting the context does not occupy a connection early.
        pending[name] = value
        return
    await session.execute(SET_LOCAL, {"name": name, "value": value})


async def enter_user_context(session: AsyncSession, user_id: uuid.UUID) -> UserContext:
    """Set `app.user_id` for the current transaction (after the session was verified)."""
    await _set_local(session, "app.user_id", str(user_id))
    return UserContext(user_id=user_id)


async def enter_invitation_context(
    session: AsyncSession, token_hash: bytes, now: datetime
) -> Invitation | None:
    """Find the pending invitation of a token and enter its organization's context.

    Steps 1-3 of ADR-0004 "Принятие приглашения под RLS": set `app.invite_token_hash`,
    read the one row the token policy shows, then set `app.org_id` from that row. There
    is no membership check: holding the token is what the invitation grants. The row is
    looked up here, by the hash, so nothing can enter an organization's context with an
    invitation obtained some other way (security review of PR #11, L3).

    None if the token matches no pending invitation; the context then stays unset.
    """
    await _set_local(session, "app.invite_token_hash", token_hash.hex())
    invitation = await session.scalar(
        select(Invitation).where(
            Invitation.token_hash == token_hash,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.expires_at > now,
        )
    )
    if invitation is None:
        return None
    await _set_local(session, "app.org_id", str(invitation.org_id))
    return invitation


async def enter_new_org_context(session: AsyncSession) -> uuid.UUID:
    """Pick the id of an organization this transaction is about to create and set
    `app.org_id` to it. Returns the id to insert the organization row with.

    There is no membership check, as there is no membership yet. For the rest of the
    transaction the id gets full tenant access under every policy, so the id is generated
    here and never taken from the caller: it cannot point at an existing organization.
    Only the `create-owner` CLI uses it (ADR-0004, "Кто ещё выставляет контекст"); a test
    keeps it out of request code.
    """
    org_id = uuid.uuid4()
    await _set_local(session, "app.org_id", str(org_id))
    return org_id


async def enter_org_context(
    session: AsyncSession, user: UserContext, org_id: uuid.UUID
) -> OrgContext:
    """Check membership, then set `app.org_id` for the current transaction.

    Non-members get `NotFound`, not a permission error, so organization ids cannot be
    probed. The membership lookup works before `app.org_id` is set thanks to the
    "own memberships" policy.
    """
    role = await session.scalar(
        select(Membership.role).where(
            Membership.org_id == org_id, Membership.user_id == user.user_id
        )
    )
    if role is None:
        raise NotFound
    await _set_local(session, "app.org_id", str(org_id))
    return OrgContext(org_id=org_id, user_id=user.user_id, role=Role(role))
