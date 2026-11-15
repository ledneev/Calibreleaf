"""Row-level security on projects (ADR-0004: tenant policy on every tenant-scoped table)."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.models import Project

from world import World

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("clean_db")]

Sessions = async_sessionmaker[AsyncSession]
NOW = datetime(2026, 11, 10, tzinfo=UTC)
SET_ORG = text("select set_config('app.org_id', :v, true)")


async def _project(sessions: Sessions, org_id: uuid.UUID, name: str) -> uuid.UUID:
    project_id = uuid.uuid4()
    async with sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(org_id)})
        s.add(Project(id=project_id, org_id=org_id, name=name, created_at=NOW))
    return project_id


async def _visible(session: AsyncSession) -> list[uuid.UUID]:
    return list((await session.scalars(select(Project.id))).all())


@pytest.fixture
async def projects(world: World, app_sessions: Sessions) -> tuple[uuid.UUID, uuid.UUID]:
    return (
        await _project(app_sessions, world.org_a, "Alpha"),
        await _project(app_sessions, world.org_b, "Beta"),
    )


async def test_without_context_nothing_is_visible(
    projects: tuple[uuid.UUID, uuid.UUID], app_sessions: Sessions
) -> None:
    async with app_sessions() as s:
        assert await _visible(s) == []


async def test_org_context_sees_only_its_projects(
    world: World, projects: tuple[uuid.UUID, uuid.UUID], app_sessions: Sessions
) -> None:
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(world.org_a)})
        assert await _visible(s) == [projects[0]]


async def test_other_org_rows_cannot_be_changed(
    world: World, projects: tuple[uuid.UUID, uuid.UUID], app_sessions: Sessions
) -> None:
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(world.org_a)})
        renamed = await s.execute(
            update(Project)
            .where(Project.id == projects[1])
            .values(name="pwned")
            .execution_options(synchronize_session=False)
        )
        deleted = await s.execute(
            delete(Project)
            .where(Project.id == projects[1])
            .execution_options(synchronize_session=False)
        )
        assert renamed.rowcount == 0  # type: ignore[attr-defined]
        assert deleted.rowcount == 0  # type: ignore[attr-defined]

    with pytest.raises(DBAPIError, match="row-level security"):
        async with app_sessions() as s, s.begin():
            await s.execute(SET_ORG, {"v": str(world.org_a)})
            s.add(Project(org_id=world.org_b, name="Planted", created_at=NOW))


async def test_names_are_unique_per_organization_ignoring_case(
    world: World, projects: tuple[uuid.UUID, uuid.UUID], app_sessions: Sessions
) -> None:
    await _project(app_sessions, world.org_b, "ALPHA")  # another organization: fine

    with pytest.raises(IntegrityError, match="uq_projects_org_id_name"):
        await _project(app_sessions, world.org_a, "ALPHA")
