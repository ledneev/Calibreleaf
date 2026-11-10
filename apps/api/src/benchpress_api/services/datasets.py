"""Datasets (decision R9, ADR-0005): uploaded once as JSON, then immutable.

An item is a flat JSON object: column names to scalars (string, number, bool, null).
The shape is checked by the request model; the configurable limits and what Postgres
cannot store (NUL in text, non-finite numbers) are checked here, with a `reason`.
"""

import math
import uuid
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import Forbidden, InvalidDataset, NameTaken, NotFound
from benchpress_api.models import Dataset
from benchpress_api.repositories import datasets
from benchpress_api.services import projects
from benchpress_api.settings import Settings
from benchpress_api.tenancy import OrgContext

Scalar = str | int | float | bool | None
_NAME_UNIQUE = "uq_datasets_org_id_project_id_name"


def check_items(items: list[dict[str, Scalar]], settings: Settings) -> list[str]:
    """Raise `InvalidDataset` if a limit is broken; return the columns in first-seen order."""
    if len(items) > settings.dataset_max_rows:
        raise InvalidDataset("too_many_rows")
    columns: dict[str, None] = {}
    for item in items:
        for key, value in item.items():
            columns.setdefault(key)
            if isinstance(value, str):
                if len(value) > settings.dataset_max_value_chars:
                    raise InvalidDataset("value_too_long")
                if "\x00" in value:  # jsonb cannot store U+0000
                    raise InvalidDataset("nul_character")
            elif isinstance(value, float) and not math.isfinite(value):
                raise InvalidDataset("non_finite_number")
        if len(columns) > settings.dataset_max_columns:
            raise InvalidDataset("too_many_columns")
    return list(columns)


async def create(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    *,
    name: str,
    items: list[dict[str, Scalar]],
    now: datetime,
    settings: Settings,
) -> Dataset:
    columns = check_items(items, settings)
    await projects.get(db, ctx, project_id)  # NotFound for another org's or a missing one
    dataset = Dataset(
        id=uuid.uuid4(),
        org_id=ctx.org_id,
        project_id=project_id,
        name=name,
        row_count=len(items),
        columns=columns,
        created_by=ctx.user_id,
        created_at=now,
    )
    db.add(dataset)
    try:
        await db.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == _NAME_UNIQUE:
            raise NameTaken from None
        raise
    await datasets.insert_items(db, ctx, dataset.id, list(items))
    return dataset


async def list_for_project(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID
) -> list[Dataset]:
    await projects.get(db, ctx, project_id)
    return await datasets.list_for_project(db, ctx, project_id)


async def get(db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID) -> Dataset:
    dataset = await datasets.get(db, ctx, dataset_id)
    if dataset is None:
        raise NotFound
    return dataset


async def items_page(
    db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID, *, offset: int, limit: int
) -> tuple[Dataset, list[dict[str, Scalar]]]:
    dataset = await get(db, ctx, dataset_id)
    page = await datasets.list_items(db, ctx, dataset_id, offset=offset, limit=limit)
    return dataset, page


async def delete(db: AsyncSession, ctx: OrgContext, dataset_id: uuid.UUID) -> None:
    """The author or an admin/owner (decision R13)."""
    dataset = await get(db, ctx, dataset_id)
    if not projects.can_modify(ctx, dataset.created_by):
        raise Forbidden
    await datasets.delete_one(db, ctx, dataset_id)
