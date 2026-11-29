"""Datasets (decision R9, ADR-0005): uploaded once as JSON, then immutable.

An item is a flat JSON object: column names to scalars (string, number, bool, null).
The shape is checked by the request model; the configurable limits and what Postgres
cannot store (U+0000, lone surrogates, non-finite numbers) are checked here, with a
`reason`.
"""

import math
import uuid
from datetime import datetime
from typing import cast

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import DatasetInUse, Forbidden, InvalidDataset, NameTaken, NotFound
from benchpress_api.models import Dataset
from benchpress_api.repositories import datasets
from benchpress_api.repositories import experiments as experiments_repo
from benchpress_api.services import projects
from benchpress_api.settings import Settings
from benchpress_api.tenancy import OrgContext
from benchpress_api.validation import check_column_name

Scalar = str | int | float | bool | None
_NAME_UNIQUE = "uq_datasets_org_id_project_id_name"
_PROJECT_FK = "fk_datasets_org_id_projects"


_SCALARS = (str, int, float, bool, type(None))


def _storable(text: str) -> bool:
    """Whether Postgres can store the text in jsonb and text columns.

    jsonb rejects U+0000, and a lone UTF-16 surrogate (`"\\ud800"` is valid JSON
    escaping, and json.loads accepts it) is not valid UTF-8 at all (ADR-0005).
    """
    if "\x00" in text:
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def parse_items(raw: object, settings: Settings) -> tuple[list[dict[str, Scalar]], list[str]]:
    """Check decoded JSON items by hand, stopping at the first problem.

    Returns the items and their columns in first-seen order, or raises `InvalidDataset`.
    The row count is checked before any item is looked at, and each item before the
    next, so the work done for an invalid upload is bounded by where it goes wrong, not
    by its size (security review of PR #12, H1: pydantic collected one error per value
    of a 10 MB body).
    """
    if not isinstance(raw, list):
        raise InvalidDataset("items_not_a_list")
    rows = cast(list[object], raw)  # decoded JSON: element types are checked below
    if not rows:
        raise InvalidDataset("no_items")
    if len(rows) > settings.dataset_max_rows:
        raise InvalidDataset("too_many_rows")
    columns: dict[str, None] = {}
    names: dict[str, str] = {}  # key as sent -> normalized column name
    items: list[dict[str, Scalar]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise InvalidDataset("item_not_an_object")
        item = cast(dict[str, object], row)  # json.loads gives str keys
        clean: dict[str, Scalar] = {}
        for key, value in item.items():
            name = names.get(key)
            if name is None:
                if not _storable(key):
                    raise InvalidDataset("invalid_unicode")
                try:
                    name = check_column_name(key)
                except ValueError:
                    raise InvalidDataset("invalid_column_name") from None
                names[key] = name
                columns.setdefault(name)
                if len(columns) > settings.dataset_max_columns:
                    raise InvalidDataset("too_many_columns")
            if name in clean:  # two keys of one item, e.g. "a" and "a ", are one column
                raise InvalidDataset("duplicate_column")
            if not isinstance(value, _SCALARS):
                raise InvalidDataset("nested_value")
            if isinstance(value, str):
                if len(value) > settings.dataset_max_value_chars:
                    raise InvalidDataset("value_too_long")
                if not _storable(value):
                    raise InvalidDataset("invalid_unicode")
            elif isinstance(value, float) and not math.isfinite(value):
                raise InvalidDataset("non_finite_number")
            clean[name] = value  # a scalar, checked above
        items.append(clean)
    return items, list(columns)


async def create(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    *,
    name: str,
    items: list[dict[str, Scalar]],
    columns: list[str],
    now: datetime,
) -> Dataset:
    """`items` and `columns` come from `parse_items`."""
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
        if violated_constraint(exc) == _PROJECT_FK:
            raise NotFound from None  # the project was deleted after it was read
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
    """The author or an admin/owner (decision R13), and only while no experiment uses it.

    The only code path that deletes a dataset (a test keeps it so). The foreign keys from
    experiments and results cascade, for the project delete; the protection of their
    results is this check, made after the row lock so a launch cannot slip in between.
    """
    dataset = await datasets.get_for_update(db, ctx, dataset_id)
    if dataset is None:
        raise NotFound
    if not projects.can_modify(ctx, dataset.created_by):
        raise Forbidden
    if await experiments_repo.dataset_has_experiments(db, ctx, dataset_id):
        raise DatasetInUse
    await datasets.delete_one(db, ctx, dataset_id)
