"""Prompts and their immutable versions (ADR-0008 section 2). Members create them."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import InvalidPrompt, NotFound
from benchpress_api.models import Prompt, PromptVersion
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import projects
from benchpress_api.services.prompt_template import variables
from benchpress_api.tenancy import OrgContext

_PROJECT_FK = "fk_prompts_org_id_projects"


@dataclass(frozen=True, slots=True)
class CreatedPrompt:
    prompt: Prompt
    version: PromptVersion


def check_text(text: str, run_settings: RunSettings) -> None:
    """The rules for a system text or user template, counted as sent: whitespace is part
    of a prompt, so nothing is trimmed or normalized before counting."""
    if "\x00" in text:
        raise InvalidPrompt("invalid_unicode")  # Postgres text cannot hold U+0000
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:  # a lone surrogate is not valid UTF-8
        raise InvalidPrompt("invalid_unicode") from None
    if size > run_settings.prompt_text_max_bytes:
        raise InvalidPrompt("too_large")


async def create(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    *,
    name: str,
    system: str,
    user_template: str,
    run_settings: RunSettings,
    now: datetime,
) -> CreatedPrompt:
    """A prompt with its first version."""
    for text in (system, user_template):
        check_text(text, run_settings)
    if not user_template.strip():
        raise InvalidPrompt("empty_template")
    await projects.get(db, ctx, project_id)  # NotFound for another org's or a missing one
    prompt = Prompt(
        id=uuid.uuid4(),
        org_id=ctx.org_id,
        project_id=project_id,
        name=name,
        created_by=ctx.user_id,
        created_at=now,
    )
    version = PromptVersion(
        id=uuid.uuid4(),
        org_id=ctx.org_id,
        prompt_id=prompt.id,
        version=1,
        system=system,
        user_template=user_template,
        variables=variables(user_template),
        created_by=ctx.user_id,
        created_at=now,
    )
    db.add(prompt)
    try:
        await db.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == _PROJECT_FK:
            raise NotFound from None  # the project was deleted after it was read
        raise
    db.add(version)
    await db.flush()
    return CreatedPrompt(prompt=prompt, version=version)
