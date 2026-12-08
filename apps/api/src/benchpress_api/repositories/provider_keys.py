import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from benchpress_api.models.provider_key import KeyStatus, Provider, ProviderKey
from benchpress_api.security.key_cipher import Sealed


@dataclass(frozen=True, slots=True)
class KeySnapshot:
    id: uuid.UUID
    revision: int
    status: KeyStatus
    sealed: Sealed


async def read_snapshot(
    db: AsyncSession | AsyncConnection, org_id: uuid.UUID, provider: Provider, *, lock: bool = False
) -> KeySnapshot | None:
    """Read only the columns granted to the future worker, under its job's tenant context."""
    stmt = select(
        ProviderKey.id,
        ProviderKey.revision,
        ProviderKey.status,
        ProviderKey.ciphertext,
        ProviderKey.nonce,
        ProviderKey.wrapped_dek,
        ProviderKey.dek_nonce,
        ProviderKey.kek_version,
    ).where(ProviderKey.org_id == org_id, ProviderKey.provider == provider)
    row = (await db.execute(stmt.with_for_update() if lock else stmt)).one_or_none()
    if row is None:
        return None
    sealed = Sealed(row.ciphertext, row.nonce, row.wrapped_dek, row.dek_nonce, row.kek_version)
    return KeySnapshot(row.id, row.revision, row.status, sealed)


def envelope(row: ProviderKey) -> Sealed:
    return Sealed(row.ciphertext, row.nonce, row.wrapped_dek, row.dek_nonce, row.kek_version)


async def ids(db: AsyncSession, org_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await db.scalars(
            select(ProviderKey.id).where(ProviderKey.org_id == org_id).order_by(ProviderKey.id)
        )
    )


async def lock_by_id(db: AsyncSession, org_id: uuid.UUID, key_id: uuid.UUID) -> ProviderKey | None:
    return await db.scalar(
        select(ProviderKey)
        .where(ProviderKey.org_id == org_id, ProviderKey.id == key_id)
        .with_for_update()
    )


async def versions(db: AsyncSession, org_id: uuid.UUID) -> list[int]:
    return list(
        await db.scalars(select(ProviderKey.kek_version).where(ProviderKey.org_id == org_id))
    )
