"""Prompts of a project and their immutable versions (ADR-0008 section 2)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from benchpress_api.auth import CsrfProtectedSession, RunSettingsDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.org_access import MemberContext
from benchpress_api.services import prompts
from benchpress_api.validation import DisplayName

router = APIRouter(prefix="/api/orgs/{org_id}", tags=["prompts"])

_TEXT = (
    "Sent to the model as is: not trimmed or normalized. At most `run.prompt_text_max_bytes` "
    "UTF-8 bytes (GET /api/limits)."
)


class PromptIn(BaseModel):
    name: DisplayName
    system: str = Field(default="", description=f"The system message, not a template. {_TEXT}")
    user_template: str = Field(
        description="The user message. `{{column}}` (a name of letters, digits and _, at "
        "most 64, not starting with a digit, no spaces inside the braces) is replaced by "
        f"the item's value of that column, once; everything else is text. {_TEXT}"
    )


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


@router.post("/projects/{project_id}/prompts", status_code=status.HTTP_201_CREATED)
async def create_prompt(
    project_id: uuid.UUID,
    body: PromptIn,
    ctx: MemberContext,
    _csrf: CsrfProtectedSession,
    db: DbSession,
    run_settings: RunSettingsDep,
) -> PromptOut:
    """A prompt with its first version. Members create."""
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
