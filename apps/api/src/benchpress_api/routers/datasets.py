"""Datasets: upload into a project, list, read items, delete."""

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, NoReturn, cast

import anyio
import anyio.to_thread
from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from benchpress_api.auth import CsrfProtectedSession, SettingsDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.errors import BodyTimeout, InvalidDataset, PayloadTooLarge
from benchpress_api.models import Dataset
from benchpress_api.org_access import MemberContext, MemberPrecheck, enter_checked
from benchpress_api.security.in_flight import InFlight, KeyedSlots, Slots
from benchpress_api.services import datasets
from benchpress_api.services.datasets import Scalar
from benchpress_api.settings import Settings
from benchpress_api.tenancy import Role
from benchpress_api.validation import ColumnName, DisplayName

router = APIRouter(prefix="/api/orgs/{org_id}", tags=["datasets"])

MAX_OFFSET = 2**31 - 1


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


async def read_body(request: Request, limit: int) -> bytes:
    """The raw body, with its size checked before it is parsed (decision R10).

    Content-Length is checked first, then the bytes actually read, so a missing or false
    header does not get around the limit.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise PayloadTooLarge
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise PayloadTooLarge
    return bytes(body)


@dataclass(frozen=True, slots=True)
class ParsedUpload:
    name: str
    items: list[dict[str, Scalar]]
    columns: list[str]


_NAME = TypeAdapter[str](DisplayName)


def parse_upload(body: bytes, settings: Settings) -> ParsedUpload:
    """Decode and check an upload. CPU-bound: the route runs it in a worker thread.

    Only the name goes through pydantic (one field, at most a few errors); the items are
    checked by hand by `datasets.parse_items`, which stops at the first problem.
    `DatasetUpload` remains the documented schema of the body.
    """
    try:
        document: Any = json.loads(body, parse_constant=_no_constants)
    except ValueError:  # includes invalid UTF-8
        raise InvalidDataset("not_json") from None
    except RecursionError:  # not a ValueError: deeply nested arrays or objects
        raise InvalidDataset("too_deep") from None
    if not isinstance(document, dict):
        raise InvalidDataset("not_an_object")
    fields = cast(dict[str, object], document)
    try:
        name = _NAME.validate_python(fields.get("name"))
    except ValidationError as exc:
        errors = [{**error, "loc": ("body", "name", *error["loc"])} for error in exc.errors()]
        raise RequestValidationError(errors) from None
    items, columns = datasets.parse_items(fields.get("items"), settings)
    return ParsedUpload(name=name, items=items, columns=columns)


def get_upload_slots(request: Request) -> Slots:
    return cast(Slots, request.app.state.upload_slots)


def get_uploads_per_user(request: Request) -> InFlight:
    return cast(InFlight, request.app.state.uploads_per_user)


def get_uploads_per_org(request: Request) -> KeyedSlots:
    return cast(KeyedSlots, request.app.state.uploads_per_org)


async def upload_slot(
    org_id: uuid.UUID,
    current: CsrfProtectedSession,
    slots: Annotated[Slots, Depends(get_upload_slots)],
    per_user: Annotated[InFlight, Depends(get_uploads_per_user)],
    per_org: Annotated[KeyedSlots, Depends(get_uploads_per_org)],
) -> AsyncIterator[None]:
    """One upload at a time per user, at most `dataset_uploads_per_org` per organization
    and the process's slots overall, all 503 uploads_busy (security reviews of PR #12:
    M-A, then M1 of the third: extra accounts of one admin must not take every slot)."""
    with per_user.hold(current.user.user_id.bytes), per_org.hold(org_id.bytes), slots.hold():
        yield


# scope="function": the slot is released when the handler returns, not after the response.
UploadSlot = Annotated[None, Depends(upload_slot, scope="function")]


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
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    request: Request,
    current: CsrfProtectedSession,
    _member: MemberPrecheck,
    _slot: UploadSlot,
    db: DbSession,
    settings: SettingsDep,
) -> DatasetOut:
    """Members upload; the dataset is immutable afterwards (ADR-0005).

    Session, CSRF, membership and an upload slot come first: a non-member or a busy
    server never gets the body read or parsed. Membership is pre-checked in its own
    short transaction, so no pooled connection is held while the body arrives; the
    write transaction checks membership again before it touches tenant data.
    """
    try:
        with anyio.fail_after(settings.dataset_body_timeout):
            raw = await read_body(request, settings.dataset_max_bytes)
    except TimeoutError:
        raise BodyTimeout from None
    # Off the event loop: decoding and checking 10 MB must not stall other requests.
    body = await anyio.to_thread.run_sync(parse_upload, raw, settings)
    # The request transaction starts here: membership and role again (MemberPrecheck's
    # role), as they may have changed while the body arrived.
    ctx = await enter_checked(db, current.user, org_id, Role.MEMBER)
    dataset = await datasets.create(
        db,
        ctx,
        project_id,
        name=body.name,
        items=body.items,
        columns=body.columns,
        now=utc_now(),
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
    # Bounded: a value past int8 was a database error (500). Far above any dataset size.
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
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
