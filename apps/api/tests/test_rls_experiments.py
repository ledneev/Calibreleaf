"""Row-level security and composite keys of the run tables (ADR-0004, ADR-0003)."""

import uuid

import pytest
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.db import Base
from benchpress_api.models import (
    DatasetItem,
    Experiment,
    ExperimentCell,
    Job,
    Project,
    Prompt,
    PromptVersion,
    Result,
)

from world import SET_ORG, Run, World, add_results, seed_run

pytestmark = pytest.mark.anyio

Sessions = async_sessionmaker[AsyncSession]

APP_READABLE = (Prompt, PromptVersion, Experiment, ExperimentCell, Result)
# Tenant tables the worker may read; job_queue is the documented exception (USING true).
WORKER_READABLE = (PromptVersion, Experiment, ExperimentCell, Result, DatasetItem)


@pytest.fixture
async def runs(world: World, app_sessions: Sessions, worker_engine: AsyncEngine) -> dict[str, Run]:
    a = await seed_run(app_sessions, world.org_a, world.alice)
    b = await seed_run(app_sessions, world.org_b, world.bob)
    for run in (a, b):
        await add_results(worker_engine, run)
    return {"a": a, "b": b}


async def _count(conn: AsyncSession | AsyncConnection, model: type[Base]) -> int:
    return await conn.scalar(select(func.count()).select_from(model)) or 0


async def test_the_app_sees_only_its_context(runs: dict[str, Run], app_sessions: Sessions) -> None:
    async with app_sessions() as s:
        assert [await _count(s, m) for m in APP_READABLE] == [0, 0, 0, 0, 0]
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(runs["a"].org_id)})
        assert [await _count(s, m) for m in APP_READABLE] == [1, 1, 1, 1, 2]
        assert await s.scalar(select(Experiment.id)) == runs["a"].experiment
        observed = text("""
            SELECT count(*), percentile_disc(0.5) WITHIN GROUP (ORDER BY latency_ms)
            FROM results WHERE cell_id=:id
        """)
        assert (await s.execute(observed, {"id": runs["a"].cell})).one() == (2, None)
        assert (await s.execute(observed, {"id": runs["b"].cell})).one() == (0, None)


async def test_the_worker_sees_one_organization_per_transaction_except_the_queue(
    runs: dict[str, Run], worker_engine: AsyncEngine
) -> None:
    async with worker_engine.begin() as conn:
        assert [await _count(conn, m) for m in WORKER_READABLE] == [0, 0, 0, 0, 0]
        # The negative control: job_queue shows every organization (ADR-0003, variant 5),
        # so the zeros above come from the tenant policies, not from an empty database.
        assert await _count(conn, Job) == 2
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(runs["a"].org_id)})
        assert [await _count(conn, m) for m in WORKER_READABLE] == [1, 1, 1, 2, 2]
        assert set((await conn.scalars(select(Result.cell_id))).all()) == {runs["a"].cell}


async def test_the_worker_cannot_write_another_organizations_rows(
    runs: dict[str, Run], worker_engine: AsyncEngine
) -> None:
    b = runs["b"]
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(runs["a"].org_id)})
        for statement in (
            update(Result).where(Result.cell_id == b.cell).values(status="succeeded"),
            update(ExperimentCell).where(ExperimentCell.id == b.cell).values(status="failed"),
            update(Experiment).where(Experiment.id == b.experiment).values(status="failed"),
        ):
            assert (await conn.execute(statement)).rowcount == 0
        with pytest.raises(ProgrammingError, match="row-level security"):
            await conn.execute(
                insert(Result).values(
                    org_id=b.org_id, cell_id=b.cell, dataset_id=b.dataset, item_idx=0, status="x"
                )
            )


async def test_the_app_cannot_write_results_or_other_columns(
    runs: dict[str, Run], app_sessions: Sessions
) -> None:
    a = runs["a"]
    for statement in (
        update(Result).values(status="succeeded"),
        delete(Result),
        update(Experiment).values(name="x"),
        update(ExperimentCell).values(model="x"),
        update(PromptVersion).values(user_template="x"),
    ):
        async with app_sessions() as s, s.begin():
            await s.execute(SET_ORG, {"v": str(a.org_id)})
            with pytest.raises(ProgrammingError, match="permission denied"):
                await s.execute(statement)
    async with app_sessions.begin() as s:
        await s.execute(SET_ORG, {"v": str(a.org_id)})
        removed = await s.scalar(
            delete(Experiment).where(Experiment.id == a.experiment).returning(Experiment.id)
        )
        assert removed is None
    # What the API does: a cancel writes the statuses.
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(a.org_id)})
        changed = await s.execute(
            update(Experiment).where(Experiment.id == a.experiment).values(status="cancelled")
        )
        assert changed.rowcount == 1  # type: ignore[attr-defined]


async def test_composite_keys_reject_another_organizations_parents(
    runs: dict[str, Run], app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    """Inserted in org A's context with org A's id, pointing at org B's rows: only the
    composite foreign keys stand in the way (the policy's check passes)."""
    a, b = runs["a"], runs["b"]
    now = utc_now()
    rows = [
        Experiment(
            id=uuid.uuid4(),
            org_id=a.org_id,
            project_id=a.project,
            dataset_id=b.dataset,
            name="x",
            status="queued",
            created_at=now,
        ),
        Experiment(
            id=uuid.uuid4(),
            org_id=a.org_id,
            project_id=b.project,
            dataset_id=a.dataset,
            name="x",
            status="queued",
            created_at=now,
        ),
        ExperimentCell(
            org_id=a.org_id,
            experiment_id=a.experiment,
            prompt_version_id=b.version,
            provider="fake",
            model="fake",
            max_output_tokens=1,
            status="queued",
            created_at=now,
        ),
        Prompt(org_id=a.org_id, project_id=b.project, name="x", created_at=now),
    ]
    for row in rows:
        async with app_sessions() as s, s.begin():
            await s.execute(SET_ORG, {"v": str(a.org_id)})
            s.add(row)
            with pytest.raises(IntegrityError, match="foreign key"):
                await s.flush()
    # The ADR-0003 cross-organization job: org A's id with org B's cell. B's own job is
    # finished first: while it is active, the partial unique index on cell_id (checked
    # before the foreign key) refuses the insert, the covert channel ADR-0003 accepts
    # because cell ids are random UUIDs.
    async with worker_engine.begin() as conn:
        await conn.execute(update(Job).where(Job.id == b.job).values(state="done"))
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(a.org_id)})
        with pytest.raises(IntegrityError, match="fk_job_queue_org_id_experiment_cells"):
            await s.execute(insert(Job).values(id=uuid.uuid4(), org_id=a.org_id, cell_id=b.cell))


async def test_deleting_a_project_removes_its_runs_and_queued_jobs(
    runs: dict[str, Run], app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    """As the app, which has no right on job_queue rows and none to delete results: the
    cascade runs as the table owner. The project has results, so a cascade-order problem
    with the dataset keys would show here."""
    a, b = runs["a"], runs["b"]
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(a.org_id)})
        await s.execute(
            update(Experiment).where(Experiment.id == a.experiment).values(status="cancelled")
        )
        await s.execute(
            update(ExperimentCell).where(ExperimentCell.id == a.cell).values(status="cancelled")
        )
        await s.execute(delete(Project).where(Project.id == a.project))

    async with worker_engine.begin() as conn:
        assert set((await conn.scalars(select(Job.id))).all()) == {b.job}
        await conn.execute(SET_ORG, {"v": str(a.org_id)})
        assert [await _count(conn, m) for m in WORKER_READABLE] == [0, 0, 0, 0, 0]


async def test_a_temp_table_cannot_shadow_the_queue_for_the_worker(
    worker_engine: AsyncEngine, runs: dict[str, Run]
) -> None:
    async with worker_engine.connect() as conn:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await conn.execute(text("create temporary table job_queue (id uuid)"))
