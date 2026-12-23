"""Prompts and their immutable versions (ADR-0008 section 2). Members create them."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.db import violated_constraint
from benchpress_api.errors import Conflict, Forbidden, InvalidPrompt, NotFound
from benchpress_api.models import Prompt, PromptVersion
from benchpress_api.repositories import projects as project_repo
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import projects
from benchpress_api.services.prompt_template import has_literal_open_braces, variables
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


def validate(system: str, user_template: str, run_settings: RunSettings) -> None:
    for value in (system, user_template):
        check_text(value, run_settings)
    if not user_template.strip():
        raise InvalidPrompt("empty_template")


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
    validate(system, user_template, run_settings)
    if not await project_repo.get_for_update(db, ctx, project_id):
        raise NotFound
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


async def append(
    db: AsyncSession,
    ctx: OrgContext,
    project_id: uuid.UUID,
    prompt_id: uuid.UUID,
    *,
    expected_version: int,
    system: str,
    user_template: str,
    run_settings: RunSettings,
    now: datetime,
) -> CreatedPrompt:
    """Serialize with other appends and project deletion without UPDATE on prompts."""
    if not await project_repo.get_for_update(db, ctx, project_id):
        raise NotFound
    prompt = await db.scalar(
        select(Prompt).where(
            Prompt.org_id == ctx.org_id, Prompt.project_id == project_id, Prompt.id == prompt_id
        )
    )
    if not prompt:
        raise NotFound
    if not projects.can_modify(ctx, prompt.created_by):
        raise Forbidden
    latest = await db.scalar(
        select(func.max(PromptVersion.version)).where(
            PromptVersion.org_id == ctx.org_id, PromptVersion.prompt_id == prompt.id
        )
    )
    if latest != expected_version:
        raise Conflict
    validate(system, user_template, run_settings)
    version = PromptVersion(
        id=uuid.uuid4(),
        org_id=ctx.org_id,
        prompt_id=prompt.id,
        version=expected_version + 1,
        system=system,
        user_template=user_template,
        variables=variables(user_template),
        created_by=ctx.user_id,
        created_at=now,
    )
    db.add(version)
    await db.flush()
    return CreatedPrompt(prompt=prompt, version=version)


@dataclass(frozen=True, slots=True)
class VersionMetadata:
    id: uuid.UUID
    prompt_id: uuid.UUID
    name: str
    version: int
    latest_version: int
    variables: list[str]
    created_at: datetime
    can_append: bool
    has_literal_open_braces: bool


async def list_versions(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID, offset: int, limit: int
) -> tuple[list[VersionMetadata], bool]:
    await projects.get(db, ctx, project_id)
    # Keep the lookahead and the latest-version window free of message text.
    candidates = (
        select(
            PromptVersion.id,
            Prompt.id.label("prompt_id"),
            Prompt.name,
            PromptVersion.version,
            func.max(PromptVersion.version).over(partition_by=Prompt.id).label("latest"),
            PromptVersion.variables,
            PromptVersion.created_at,
            Prompt.created_by,
        )
        .join(
            Prompt, (Prompt.id == PromptVersion.prompt_id) & (Prompt.org_id == PromptVersion.org_id)
        )
        .where(
            Prompt.org_id == ctx.org_id,
            PromptVersion.org_id == ctx.org_id,
            Prompt.project_id == project_id,
        )
        .order_by(PromptVersion.created_at.desc(), PromptVersion.id.desc())
        .offset(offset)
        .limit(limit + 1)
        .subquery()
    )
    # Count at most limit + 1 metadata rows, then read only this page's templates.
    page = (
        select(candidates, func.count().over().label("size_with_lookahead"))
        .order_by(candidates.c.created_at.desc(), candidates.c.id.desc())
        .limit(limit)
        .subquery()
    )
    rows = (
        await db.execute(
            select(page, PromptVersion.user_template)
            .join(
                PromptVersion,
                (PromptVersion.org_id == ctx.org_id)
                & (PromptVersion.prompt_id == page.c.prompt_id)
                & (PromptVersion.id == page.c.id),
            )
            .order_by(page.c.created_at.desc(), page.c.id.desc())
        )
    ).all()
    items = [
        VersionMetadata(
            row.id,
            row.prompt_id,
            row.name,
            row.version,
            row.latest,
            row.variables,
            row.created_at,
            projects.can_modify(ctx, row.created_by),
            has_literal_open_braces(row.user_template),
        )
        for row in rows
    ]
    return items, bool(rows) and rows[0].size_with_lookahead > limit


async def get_version(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID, version_id: uuid.UUID
) -> CreatedPrompt:
    row = (
        await db.execute(
            select(Prompt, PromptVersion)
            .join(
                PromptVersion,
                (Prompt.id == PromptVersion.prompt_id) & (Prompt.org_id == PromptVersion.org_id),
            )
            .where(
                Prompt.org_id == ctx.org_id,
                Prompt.project_id == project_id,
                PromptVersion.id == version_id,
            )
        )
    ).one_or_none()
    if not row:
        raise NotFound
    return CreatedPrompt(*row)
