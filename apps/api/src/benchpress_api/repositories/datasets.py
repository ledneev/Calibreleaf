"""Datasets and their items, of one organization. Every function takes an `OrgContext`."""

import uuid
from typing import Any

from sqlalchemy import delete, exists, insert, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.models import Dataset, DatasetItem
from benchpress_api.tenancy import OrgContext


async def list_for_project(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID
) -> list[Dataset]:
    rows = await db.scalars(
        select(Dataset)
        .where(Dataset.org_id == ctx.org_id, Dataset.project_id == project_id)
        .order_by(Dataset.name, Dataset.id)
    )
    return list(rows.all())


async def get(db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID) -> Dataset | None:
    return await db.scalar(
        select(Dataset).where(Dataset.org_id == ctx.org_id, Dataset.id == dataset_id)
    )


async def get_for_update(
    db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID
) -> Dataset | None:
    """Lock the dataset row (only in the delete path).

    FOR UPDATE conflicts with the FOR KEY SHARE that an experiment's insert takes through
    its foreign key, so a launch on this dataset either commits first (and the delete then
    sees it) or waits until the delete is done (and then finds no dataset).
    """
    return await db.scalar(
        select(Dataset)
        .where(Dataset.org_id == ctx.org_id, Dataset.id == dataset_id)
        .with_for_update()
    )


async def insert_items(
    db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID, items: list[dict[str, Any]]
) -> None:
    """One multi-row INSERT batch (executemany), not one ORM object per item."""
    await db.execute(
        insert(DatasetItem),
        [
            {"org_id": ctx.org_id, "dataset_id": dataset_id, "idx": idx, "data": data}
            for idx, data in enumerate(items)
        ],
    )


async def list_items(
    db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID, *, offset: int, limit: int
) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(DatasetItem.data)
        .where(DatasetItem.org_id == ctx.org_id, DatasetItem.dataset_id == dataset_id)
        .order_by(DatasetItem.idx)
        .offset(offset)
        .limit(limit)
    )
    return list(rows.all())


async def expected_items(
    db: AsyncSession,
    ctx: OrgContext,
    dataset_id: uuid.UUID,
    names: list[str],
    *,
    offset: int,
    limit: int,
) -> list[dict[str, Any]]:
    """Project only requested keys. Preserve absent keys and explicit JSON null separately."""
    rows = await db.scalars(
        text("""
        SELECT (SELECT coalesce(jsonb_object_agg(k, d.data -> k), '{}'::jsonb)
                FROM unnest(CAST(:names AS text[])) k WHERE d.data ? k)
        FROM dataset_items d WHERE d.org_id=:org AND d.dataset_id=:dataset
        ORDER BY d.idx LIMIT :limit OFFSET :offset
    """),
        dict(names=names, org=ctx.org_id, dataset=dataset_id, offset=offset, limit=limit),
    )
    return list(rows.all())


async def has_datasets_not_by(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    """Whether the project holds a dataset someone else created (unknown author counts)."""
    found = await db.scalar(
        select(
            exists().where(
                Dataset.org_id == ctx.org_id,
                Dataset.project_id == project_id,
                or_(Dataset.created_by.is_(None), Dataset.created_by != user_id),
            )
        )
    )
    return bool(found)


async def delete_one(db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID) -> None:
    """Items go with it (ON DELETE CASCADE)."""
    await db.execute(
        delete(Dataset)
        .where(Dataset.org_id == ctx.org_id, Dataset.id == dataset_id)
        .execution_options(synchronize_session=False)
    )
