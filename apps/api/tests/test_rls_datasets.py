"""Row-level security and composite keys on datasets and dataset_items (ADR-0004)."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.models import Dataset, DatasetItem, Project

from world import World

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("clean_db")]

Sessions = async_sessionmaker[AsyncSession]
NOW = datetime(2026, 11, 10, tzinfo=UTC)
SET_ORG = text("select set_config('app.org_id', :v, true)")


async def _seed(sessions: Sessions, org_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """A project with one dataset of two items; returns (project_id, dataset_id)."""
    project_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    async with sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(org_id)})
        s.add(Project(id=project_id, org_id=org_id, name="P", created_at=NOW))
        await s.flush()
        s.add(
            Dataset(
                id=dataset_id,
                org_id=org_id,
                project_id=project_id,
                name="D",
                row_count=2,
                columns=["q"],
                created_at=NOW,
            )
        )
        await s.flush()
        s.add_all(
            DatasetItem(org_id=org_id, dataset_id=dataset_id, idx=i, data={"q": str(i)})
            for i in range(2)
        )
    return project_id, dataset_id


@pytest.fixture
async def seeded(world: World, app_sessions: Sessions) -> dict[str, tuple[uuid.UUID, uuid.UUID]]:
    return {
        "a": await _seed(app_sessions, world.org_a),
        "b": await _seed(app_sessions, world.org_b),
    }


async def _counts(session: AsyncSession) -> tuple[int, int]:
    datasets = await session.scalar(select(func.count()).select_from(Dataset)) or 0
    items = await session.scalar(select(func.count()).select_from(DatasetItem)) or 0
    return datasets, items


async def test_visibility_follows_the_org_context(
    world: World, seeded: dict[str, tuple[uuid.UUID, uuid.UUID]], app_sessions: Sessions
) -> None:
    async with app_sessions() as s:
        assert await _counts(s) == (0, 0)
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(world.org_a)})
        assert await _counts(s) == (1, 2)
        assert await s.scalar(select(Dataset.id)) == seeded["a"][1]


async def test_other_org_rows_cannot_be_changed(
    world: World, seeded: dict[str, tuple[uuid.UUID, uuid.UUID]], app_sessions: Sessions
) -> None:
    _, b_dataset = seeded["b"]
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(world.org_a)})
        for statement in (
            update(Dataset).where(Dataset.id == b_dataset).values(name="x"),
            delete(Dataset).where(Dataset.id == b_dataset),
            update(DatasetItem).where(DatasetItem.dataset_id == b_dataset).values(data={}),
        ):
            result = await s.execute(statement.execution_options(synchronize_session=False))
            assert result.rowcount == 0  # type: ignore[attr-defined]

    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_sessions() as s, s.begin():
            await s.execute(SET_ORG, {"v": str(world.org_a)})
            await s.execute(delete(DatasetItem).where(DatasetItem.dataset_id == b_dataset))

    with pytest.raises(DBAPIError, match="row-level security"):
        async with app_sessions() as s, s.begin():
            await s.execute(SET_ORG, {"v": str(world.org_a)})
            s.add(DatasetItem(org_id=world.org_b, dataset_id=b_dataset, idx=9, data={}))


async def test_a_dataset_cannot_point_at_a_project_of_another_organization(
    world: World, seeded: dict[str, tuple[uuid.UUID, uuid.UUID]], app_sessions: Sessions
) -> None:
    b_project, _ = seeded["b"]
    with pytest.raises(IntegrityError, match="fk_datasets_org_id_projects"):
        async with app_sessions() as s, s.begin():
            await s.execute(SET_ORG, {"v": str(world.org_a)})
            s.add(
                Dataset(
                    org_id=world.org_a,
                    project_id=b_project,
                    name="planted",
                    row_count=0,
                    columns=[],
                    created_at=NOW,
                )
            )


async def test_an_item_cannot_join_a_dataset_of_another_organization(
    world: World, seeded: dict[str, tuple[uuid.UUID, uuid.UUID]], app_sessions: Sessions
) -> None:
    _, b_dataset = seeded["b"]
    with pytest.raises(IntegrityError, match="fk_dataset_items_org_id_datasets"):
        async with app_sessions() as s, s.begin():
            await s.execute(SET_ORG, {"v": str(world.org_a)})
            s.add(DatasetItem(org_id=world.org_a, dataset_id=b_dataset, idx=9, data={}))


async def test_deleting_a_project_deletes_its_datasets_and_items(
    world: World, seeded: dict[str, tuple[uuid.UUID, uuid.UUID]], app_sessions: Sessions
) -> None:
    a_project, _ = seeded["a"]
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(world.org_a)})
        await s.execute(delete(Project).where(Project.id == a_project))
        assert await _counts(s) == (0, 0)
