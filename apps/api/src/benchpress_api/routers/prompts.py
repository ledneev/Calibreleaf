"""Prompts of a project and their immutable versions (ADR-0008 section 2)."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import BaseModel, Field, TypeAdapter

from benchpress_api.auth import CsrfProtectedSession, RunSettingsDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.org_access import MemberContext, MemberPrecheck, enter_checked
from benchpress_api.request_body import body_schema, read_json
from benchpress_api.routers.budget import check_session, lock_writer
from benchpress_api.services import prompts
from benchpress_api.tenancy import Role
from benchpress_api.validation import DisplayName

router = APIRouter(prefix="/api/orgs/{org_id}", tags=["prompts"])

_TEXT = (
    "Sent to the model as is: not trimmed or normalized. At most `run.prompt_text_max_bytes` "
    "UTF-8 bytes (GET /api/limits)."
)


class PromptText(BaseModel, extra="forbid"):
    system: str = Field(default="", description=f"The system message, not a template. {_TEXT}")
    user_template: str = Field(
        description="The user message. `{{column}}` (a name of letters, digits and _, at "
        "most 64, not starting with a digit, no spaces inside the braces) is replaced by "
        f"the item's value of that column, once; everything else is text. {_TEXT}"
    )


class PromptIn(PromptText):
    name: DisplayName


class AppendVersionIn(PromptText):
    expected_version: int = Field(ge=1, le=2**31 - 2, strict=True)


CREATE = TypeAdapter(PromptIn)
APPEND = TypeAdapter(AppendVersionIn)


class PromptVersionPage(BaseModel):
    items: list[prompts.VersionMetadata]
    has_more: bool


class PromptVersionOut(BaseModel):
    id: uuid.UUID
    version: int
    system: str
    user_template: str
    variables: list[str] = Field(description="The template's columns, in first-seen order.")
    created_at: datetime


class PromptOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    created_by: uuid.UUID | None
    created_at: datetime
    version: PromptVersionOut


def _out(created: prompts.CreatedPrompt) -> PromptOut:
    prompt, version = created.prompt, created.version
    return PromptOut(
        id=prompt.id,
        project_id=prompt.project_id,
        name=prompt.name,
        created_by=prompt.created_by,
        created_at=prompt.created_at,
        version=PromptVersionOut(
            id=version.id,
            version=version.version,
            system=version.system,
            user_template=version.user_template,
            variables=version.variables,
            created_at=version.created_at,
        ),
    )


@router.get("/projects/{project_id}/prompt-versions")
async def list_prompt_versions(
    project_id: uuid.UUID,
    ctx: MemberContext,
    db: DbSession,
    offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> PromptVersionPage:
    """Project versions in descending creation order. Message text requires an explicit read."""
    rows = await prompts.list_versions(db, ctx, project_id, offset, limit + 1)
    return PromptVersionPage(items=rows[:limit], has_more=len(rows) > limit)


@router.get("/projects/{project_id}/prompt-versions/{version_id}")
async def get_prompt_version(
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    response: Response,
    ctx: MemberContext,
    db: DbSession,
) -> PromptOut:
    response.headers["Cache-Control"] = "no-store"
    return _out(await prompts.get_version(db, ctx, project_id, version_id))


@router.post(
    "/projects/{project_id}/prompts",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=body_schema(CREATE),
)
async def create_prompt(
    project_id: uuid.UUID,
    org_id: uuid.UUID,
    request: Request,
    current: CsrfProtectedSession,
    _member: MemberPrecheck,
    db: DbSession,
    run_settings: RunSettingsDep,
) -> PromptOut:
    """Save a new prompt with immutable version one."""
    # Each ASCII byte may be a six-byte JSON escape. Allow two messages and metadata.
    body = await read_json(request, CREATE, limit=12 * run_settings.prompt_text_max_bytes + 8192)
    ctx = await enter_checked(db, current.user, org_id, Role.MEMBER)
    ctx = await lock_writer(db, request, current, ctx)
    created = await prompts.create(
        db,
        ctx,
        project_id,
        name=body.name,
        system=body.system,
        user_template=body.user_template,
        run_settings=run_settings,
        now=utc_now(),
    )
    await check_session(db, request, current)
    return _out(created)


@router.post(
    "/projects/{project_id}/prompts/{prompt_id}/versions",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=body_schema(APPEND),
)
async def append_prompt_version(
    project_id: uuid.UUID,
    prompt_id: uuid.UUID,
    org_id: uuid.UUID,
    request: Request,
    current: CsrfProtectedSession,
    _member: MemberPrecheck,
    db: DbSession,
    run_settings: RunSettingsDep,
) -> PromptOut:
    """Append as the prompt author or an admin. A stale latest version returns 409."""
    body = await read_json(request, APPEND, limit=12 * run_settings.prompt_text_max_bytes + 8192)
    ctx = await enter_checked(db, current.user, org_id, Role.MEMBER)
    ctx = await lock_writer(db, request, current, ctx)
    created = await prompts.append(
        db,
        ctx,
        project_id,
        prompt_id,
        expected_version=body.expected_version,
        system=body.system,
        user_template=body.user_template,
        run_settings=run_settings,
        now=utc_now(),
    )
    await check_session(db, request, current)
    return _out(created)
