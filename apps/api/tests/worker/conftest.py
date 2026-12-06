import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.run_settings import RunSettings

from world import Run, World, seed_run


@pytest.fixture
def run_settings() -> RunSettings:
    return RunSettings(max_running_per_org=1, job_lease_seconds=12, job_heartbeat_seconds=4)


@pytest.fixture
async def run_a(world: World, app_sessions: async_sessionmaker[AsyncSession]) -> Run:
    return await seed_run(app_sessions, world.org_a, world.alice, items=3)
