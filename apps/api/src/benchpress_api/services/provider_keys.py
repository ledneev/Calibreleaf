"""Provider-key metadata and tenant-scoped writes after authorization."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import case, delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.errors import NotFound, ProviderKeyConflict
from benchpress_api.models import Membership, ProviderKey, ProviderKeyEvent
from benchpress_api.models.provider_key import KeyEvent, KeyStatus, Provider
from benchpress_api.providers.groq import KeyCheck
from benchpress_api.security.key_cipher import KeyCipher
from benchpress_api.tenancy import OrgContext


class ProviderKeyMemberView(BaseModel):
    # Forbid extra fields so union serialization cannot mistake the two views for one another.
    model_config = ConfigDict(extra="forbid")

    provider: Provider
    status: KeyStatus
    last_used_at: datetime | None


class ProviderKeyManagerView(ProviderKeyMemberView):
    id: uuid.UUID
    revision: int
    label: str
    last4: str


@dataclass(frozen=True, slots=True)
class KeyTarget:
    provider: Provider
    id: uuid.UUID
    expected_revision: int | None = None


async def list_views(
    db: AsyncSession, ctx: OrgContext
) -> list[ProviderKeyManagerView] | list[ProviderKeyMemberView]:
    # The role and metadata come from one database snapshot. A concurrent demotion cannot
    # pair a newly read row with manager privileges from an earlier membership lookup.
    manager = Membership.role.in_(("owner", "admin"))
    rows = (
        await db.execute(
            select(
                Membership.role,
                ProviderKey.provider,
                ProviderKey.status,
                ProviderKey.last_used_at,
                case((manager, ProviderKey.id)).label("id"),
                case((manager, ProviderKey.revision)).label("revision"),
                case((manager, ProviderKey.label)).label("label"),
                case((manager, ProviderKey.last4)).label("last4"),
            )
            .select_from(Membership)
            .outerjoin(ProviderKey, ProviderKey.org_id == Membership.org_id)
            .where(Membership.org_id == ctx.org_id, Membership.user_id == ctx.user_id)
            .order_by(ProviderKey.provider)
        )
    ).all()
    if not rows:
        raise NotFound
    if rows[0].role in ("owner", "admin"):
        return [
            ProviderKeyManagerView(
                provider=row.provider,
                status=row.status,
                last_used_at=row.last_used_at,
                id=row.id,
                revision=row.revision,
                label=row.label,
                last4=row.last4,
            )
            for row in rows
            if row.provider is not None
        ]
    return [
        ProviderKeyMemberView(
            provider=row.provider,
            status=row.status,
            last_used_at=row.last_used_at,
        )
        for row in rows
        if row.provider is not None
    ]


@dataclass(frozen=True, slots=True)
class KeyIdentity:
    id: uuid.UUID
    revision: int
    kek_version: int


async def require_target(
    db: AsyncSession, ctx: OrgContext, target: KeyTarget, *, lock: bool = False
) -> KeyIdentity | None:
    query = select(ProviderKey.id, ProviderKey.revision, ProviderKey.kek_version).where(
        ProviderKey.org_id == ctx.org_id, ProviderKey.provider == target.provider
    )
    row = (await db.execute(query.with_for_update() if lock else query)).one_or_none()
    if target.expected_revision is None:
        if row is not None:
            raise ProviderKeyConflict
        return None
    if row is None or row.id != target.id or row.revision != target.expected_revision:
        raise ProviderKeyConflict
    return KeyIdentity(row.id, row.revision, row.kek_version)


async def event(
    db: AsyncSession, ctx: OrgContext, target: KeyTarget, kind: KeyEvent, version: int | None
) -> None:
    await db.execute(
        insert(ProviderKeyEvent)
        .inline()
        .values(
            id=uuid.uuid4(),
            org_id=ctx.org_id,
            key_id=target.id,
            provider=target.provider,
            actor_user_id=ctx.user_id,
            event=kind,
            kek_version=version,
        )
    )


async def store_key(
    db: AsyncSession,
    ctx: OrgContext,
    target: KeyTarget,
    plaintext: SecretStr,
    check: KeyCheck,
    cipher: KeyCipher,
) -> ProviderKeyManagerView:
    assert check.outcome in ("valid", "unverified")
    sealed = cipher.seal(ctx.org_id, target.id, target.provider, plaintext)
    suffix = plaintext.get_secret_value()[-4:]
    values = {
        "last4": suffix,
        "status": check.outcome,
        "last_error_code": check.error,
        "ciphertext": sealed.ciphertext,
        "nonce": sealed.nonce,
        "wrapped_dek": sealed.wrapped_dek,
        "dek_nonce": sealed.dek_nonce,
        "kek_version": sealed.kek_version,
    }
    if target.expected_revision is None:
        revision = 1
        await db.execute(
            insert(ProviderKey).values(
                **values,
                id=target.id,
                org_id=ctx.org_id,
                provider=target.provider,
                label="Groq",
                revision=revision,
                created_by=ctx.user_id,
            )
        )
        kind: KeyEvent = "created"
    else:
        revision = target.expected_revision + 1
        changed = await db.scalar(
            update(ProviderKey)
            .where(
                ProviderKey.org_id == ctx.org_id,
                ProviderKey.provider == target.provider,
                ProviderKey.id == target.id,
                ProviderKey.revision == target.expected_revision,
            )
            .values(
                **values, revision=revision, last_used_at=None, updated_at=func.clock_timestamp()
            )
            .returning(ProviderKey.id)
        )
        if changed is None:
            raise ProviderKeyConflict
        kind = "replaced"
    await event(db, ctx, target, kind, sealed.kek_version)
    if check.outcome == "valid":
        await event(db, ctx, target, "verified", sealed.kek_version)
    return ProviderKeyManagerView(
        id=target.id,
        revision=revision,
        provider=target.provider,
        label="Groq",
        last4=suffix,
        status=check.outcome,
        last_used_at=None,
    )


async def delete_key(db: AsyncSession, ctx: OrgContext, target: KeyTarget, version: int) -> None:
    removed = await db.scalar(
        delete(ProviderKey)
        .where(
            ProviderKey.org_id == ctx.org_id,
            ProviderKey.provider == target.provider,
            ProviderKey.id == target.id,
            ProviderKey.revision == target.expected_revision,
        )
        .returning(ProviderKey.id)
    )
    if removed is None:
        raise ProviderKeyConflict
    await event(db, ctx, target, "deleted", version)
