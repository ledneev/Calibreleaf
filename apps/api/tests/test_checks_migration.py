"""Exercise revision 0015 with and without checked experiments under FORCE RLS."""

import anyio
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from world import SET_ORG, World, seed_run

pytestmark = pytest.mark.anyio
Sessions = async_sessionmaker[AsyncSession]


async def test_old_run_survives_round_trip(
    app_sessions: Sessions, app_engine: AsyncEngine, world: World, alembic_config: Config
) -> None:
    try:
        await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0014")
        run = await seed_run(app_sessions, world.org_a, world.alice)
        await anyio.to_thread.run_sync(command.upgrade, alembic_config, "head")
        async with app_engine.connect() as conn:
            await conn.execute(SET_ORG, {"v": str(run.org_id)})
            assert (
                await conn.execute(text("select id, check_count, check_profile from experiments"))
            ).one() == (run.experiment, 0, None)
        await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0014")
        async with app_engine.connect() as conn:
            await conn.execute(SET_ORG, {"v": str(run.org_id)})
            assert (await conn.scalar(text("select id from experiments"))) == run.experiment
    finally:
        await anyio.to_thread.run_sync(command.upgrade, alembic_config, "head")


async def test_hidden_checked_fake_refuses_downgrade_before_initialize(
    app_sessions: Sessions, app_engine: AsyncEngine, world: World, alembic_config: Config
) -> None:
    await seed_run(app_sessions, world.org_a, world.alice)
    run = await seed_run(app_sessions, world.org_b, world.bob, checks=({"kind": "json_valid"},))
    try:
        with pytest.raises(IntegrityError, match="require_no_checks"):
            await anyio.to_thread.run_sync(command.downgrade, alembic_config, "0014")
        async with app_engine.connect() as conn:
            await conn.execute(SET_ORG, {"v": str(run.org_id)})
            assert await conn.scalar(text("select count(*) from check_results")) == 0
            assert (
                await conn.scalar(text("select experiment_id from experiment_checks"))
                == run.experiment
            )
    finally:
        await anyio.to_thread.run_sync(command.upgrade, alembic_config, "head")
