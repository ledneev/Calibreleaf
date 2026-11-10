"""Datasets: upload into a project, list, read items, delete."""

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, NoReturn

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError

from benchpress_api.auth import CsrfProtectedSession, SettingsDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.errors import InvalidDataset, PayloadTooLarge
from benchpress_api.models import Dataset
from benchpress_api.org_access import MemberContext
from benchpress_api.services import datasets
from benchpress_api.services.datasets import Scalar
from benchpress_api.validation import ColumnName, DisplayName

router = APIRouter(prefix="/api/orgs/{org_id}", tags=["datasets"])


class DatasetUpload(BaseModel):
    name: DisplayName
    # Each item a flat object; CSV is parsed by the browser into this shape.
    items: list[dict[ColumnName, Scalar]] = Field(min_length=1)


class DatasetOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    row_count: int
    columns: list[str]
    created_by: uuid.UUID | None
    created_at: datetime


class ItemsPage(BaseModel):
    dataset: DatasetOut
    offset: int
    items: list[dict[str, Scalar]]


def _out(dataset: Dataset) -> DatasetOut:
    return DatasetOut(
        id=dataset.id,
        project_id=dataset.project_id,
        name=dataset.name,
        row_count=dataset.row_count,
        columns=dataset.columns,
        created_by=dataset.created_by,
        created_at=dataset.created_at,
    )


def _no_constants(name: str) -> NoReturn:
    # json.loads accepts NaN and Infinity by default; JSON does not, nor does jsonb.
    raise InvalidDataset("non_finite_number")


async def read_upload(request: Request, settings: SettingsDep) -> DatasetUpload:
    """The body, with its size checked before it is parsed (decision R10).

    Content-Length is checked first, then the bytes actually read, so a missing or false
    header does not get around the limit. Declared before the membership check in the
    route: a slow upload must not hold a pooled connection while it arrives.
    """
    limit = settings.dataset_max_bytes
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise PayloadTooLarge
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise PayloadTooLarge
    try:
        document: Any = json.loads(bytes(body), parse_constant=_no_constants)
    except ValueError:  # includes invalid UTF-8
        raise InvalidDataset("not_json") from None
    try:
        return DatasetUpload.model_validate(document)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from None


UploadBody = Annotated[DatasetUpload, Depends(read_upload)]


@router.post(
    "/projects/{project_id}/datasets",
    status_code=status.HTTP_201_CREATED,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": DatasetUpload.model_json_schema()}},
        }
    },
)
async def upload_dataset(
    project_id: uuid.UUID,
    _csrf: CsrfProtectedSession,
    body: UploadBody,
    ctx: MemberContext,
    db: DbSession,
    settings: SettingsDep,
) -> DatasetOut:
    """Members upload; the dataset is immutable afterwards (ADR-0005)."""
    dataset = await datasets.create(
        db, ctx, project_id, name=body.name, items=body.items, now=utc_now(), settings=settings
    )
    return _out(dataset)


@router.get("/projects/{project_id}/datasets")
async def list_datasets(
    project_id: uuid.UUID, ctx: MemberContext, db: DbSession
) -> list[DatasetOut]:
    return [_out(d) for d in await datasets.list_for_project(db, ctx, project_id)]


@router.get("/datasets/{dataset_id}")
async def get_dataset(dataset_id: uuid.UUID, ctx: MemberContext, db: DbSession) -> DatasetOut:
    return _out(await datasets.get(db, ctx, dataset_id))


@router.get("/datasets/{dataset_id}/items")
async def list_dataset_items(
    dataset_id: uuid.UUID,
    ctx: MemberContext,
    db: DbSession,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ItemsPage:
    dataset, page = await datasets.items_page(db, ctx, dataset_id, offset=offset, limit=limit)
    return ItemsPage(dataset=_out(dataset), offset=offset, items=page)


@router.delete("/datasets/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dataset(
    dataset_id: uuid.UUID, ctx: MemberContext, _csrf: CsrfProtectedSession, db: DbSession
) -> None:
    """The author or an admin/owner."""
    await datasets.delete(db, ctx, dataset_id)
