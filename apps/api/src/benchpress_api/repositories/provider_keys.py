import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models.provider_key import ProviderKey
from benchpress_api.security.key_cipher import Sealed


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
