"""Deleting a project while a dataset is being uploaded into it (security review of PR #12, M3).

R13 / projects decision 5: a member deletes their own project only while it holds no one
else's datasets. Without a lock, the check does not see an upload still in progress; the
DELETE then waits for the upload's foreign-key lock and, once it commits, the cascade
deletes the dataset that was just accepted with 201.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import anyio
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.errors import NotFound, ProjectHasForeignDatasets
from benchpress_api.models import Dataset, Project
from benchpress_api.services import datasets, projects
from benchpress_api.tenancy import OrgContext, enter_org_context, enter_user_context

from world import World

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("clean_db")]

Sessions = async_sessionmaker[AsyncSession]
NOW = datetime(2026, 11, 15, tzinfo=UTC)


async def _ctx(s: AsyncSession, user: uuid.UUID, world: World) -> OrgContext:
    return await enter_org_context(s, await enter_user_context(s, user), world.org_a)


async def _carols_project(sessions: Sessions, world: World) -> uuid.UUID:
    async with sessions() as s, s.begin():
        project = await projects.create(
            s, await _ctx(s, world.carol, world), name="Carol's", description="", now=NOW
        )
        return project.id


async def _datasets_in(sessions: Sessions, world: World, project_id: uuid.UUID) -> int:
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(world.org_a)})
        query = select(func.count()).select_from(Dataset).where(Dataset.project_id == project_id)
        return await s.scalar(query) or 0


async def _wait_until_a_query_waits_on_a_lock(sessions: Sessions) -> None:
    """The deleting transaction is blocked behind the upload (its lock, or its DELETE)."""
    with anyio.fail_after(10):
        while True:
            async with sessions() as s:
                waiting = await s.scalar(
                    text(
                        "select count(*) from pg_stat_activity"
                        " where wait_event_type = 'Lock' and pid <> pg_backend_pid()"
                    )
                )
            if waiting:
                return
            await anyio.sleep(0.05)


async def test_delete_waits_for_an_upload_in_progress_and_refuses(
    world: World, app_sessions: Sessions
) -> None:
    project_id = await _carols_project(app_sessions, world)
    inserted, release = anyio.Event(), anyio.Event()
    outcome: list[str] = []

    async def alice_uploads() -> None:
        async with app_sessions() as s, s.begin():
            await datasets.create(
                s,
                await _ctx(s, world.alice, world),
                project_id,
                name="Alice's",
                items=[{"q": "1"}],
                columns=["q"],
                now=NOW,
            )
            inserted.set()
            await release.wait()  # still uncommitted while carol deletes

    async def carol_deletes() -> None:
        try:
            async with app_sessions() as s, s.begin():
                await projects.delete(s, await _ctx(s, world.carol, world), project_id)
            outcome.append("deleted")
        except ProjectHasForeignDatasets:
            outcome.append("refused")

    with anyio.fail_after(30):
        async with anyio.create_task_group() as tg:
            tg.start_soon(alice_uploads)
            await inserted.wait()
            tg.start_soon(carol_deletes)
            await _wait_until_a_query_waits_on_a_lock(app_sessions)
            release.set()

    assert outcome == ["refused"]
    assert await _datasets_in(app_sessions, world, project_id) == 1


async def test_upload_into_a_project_deleted_meanwhile_is_404(
    world: World, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = await _carols_project(app_sessions, world)
    original: Callable[[AsyncSession, OrgContext, uuid.UUID], Awaitable[Project]] = projects.get
    deleted: list[uuid.UUID] = []

    async def get_then_project_is_deleted(
        db: AsyncSession, ctx: OrgContext, pid: uuid.UUID
    ) -> Project:
        project = await original(db, ctx, pid)
        if not deleted:  # projects.delete calls get too: only the upload's call deletes
            deleted.append(pid)
            async with app_sessions() as s, s.begin():  # committed before the insert
                await projects.delete(s, await _ctx(s, world.alice, world), pid)
        return project

    monkeypatch.setattr(projects, "get", get_then_project_is_deleted)

    with pytest.raises(NotFound):
        async with app_sessions() as s, s.begin():
            await datasets.create(
                s,
                await _ctx(s, world.alice, world),
                project_id,
                name="Late",
                items=[{"q": "1"}],
                columns=["q"],
                now=NOW,
            )
