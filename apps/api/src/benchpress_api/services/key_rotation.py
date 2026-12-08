"""Operator-only rotation using the application's tenant-restricted DB role."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.db import SET_LOCAL
from benchpress_api.errors import NotFound
from benchpress_api.models import Organization, ProviderKey
from benchpress_api.repositories import provider_keys
from benchpress_api.security.key_cipher import LocalKeyCipher, ProviderKeyUnreadable


@dataclass(slots=True)
class Rotation:
    scanned: int = 0
    rewrapped: int = 0
    already_current: int = 0
    remaining_non_current: int = 0
    unreadable: int = 0
    failed: int = 0


async def _enter_org(db: AsyncSession, org_id: uuid.UUID) -> None:
    await db.execute(SET_LOCAL, {"name": "app.org_id", "value": str(org_id)})


async def rewrap_keys(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, cipher: LocalKeyCipher
) -> Rotation:
    result = Rotation()
    async with sessions() as db, db.begin():
        await _enter_org(db, org_id)
        if await db.scalar(select(Organization.id).where(Organization.id == org_id)) is None:
            raise NotFound
        key_ids = await provider_keys.ids(db, org_id)
    for key_id in key_ids:
        async with sessions() as db, db.begin():
            await _enter_org(db, org_id)
            row = await provider_keys.lock_by_id(db, org_id, key_id)
            if row is None:
                continue
            result.scanned += 1
            if row.kek_version == cipher.current_version:
                result.already_current += 1
                continue
            if row.kek_version > cipher.current_version:
                result.failed += 1
                continue
            try:
                sealed = cipher.rewrap(org_id, key_id, row.provider, provider_keys.envelope(row))
            except ProviderKeyUnreadable:
                result.unreadable += 1
                continue
            await db.execute(
                update(ProviderKey)
                .where(ProviderKey.org_id == org_id, ProviderKey.id == key_id)
                .values(
                    wrapped_dek=sealed.wrapped_dek,
                    dek_nonce=sealed.dek_nonce,
                    kek_version=sealed.kek_version,
                )
            )
        result.rewrapped += 1
    async with sessions() as db, db.begin():
        await _enter_org(db, org_id)
        result.remaining_non_current = sum(
            version != cipher.current_version
            for version in await provider_keys.versions(db, org_id)
        )
    return result
