"""Database roles and privileges that row-level security depends on (ADR-0004)."""

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from benchpress_api.db import create_engine
from benchpress_api.models import Organization

from world import World

pytestmark = pytest.mark.anyio


@pytest.mark.usefixtures("migrated")
async def test_app_role_is_subject_to_rls(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    select r.rolsuper, r.rolbypassrls,
                           (select count(*) from pg_class c where c.relowner = r.oid) as owned
                    from pg_roles r where r.rolname = 'benchpress_app'
                    """
                )
            )
        ).one()

    assert tuple(row) == (False, False, 0)


@pytest.mark.usefixtures("migrated")
async def test_only_the_bootstrap_superuser_bypasses_rls(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        roles = (
            await conn.scalars(
                text(
                    "select rolname from pg_roles"
                    " where (rolsuper or rolbypassrls) and rolname not like 'pg\\_%'"
                )
            )
        ).all()

    # "benchpress" is the container's POSTGRES_USER; no application role may appear here.
    assert roles == ["benchpress"]


@pytest.mark.usefixtures("migrated")
async def test_app_role_has_no_rights_on_alembic_version(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        allowed = await conn.scalar(
            text(
                "select has_table_privilege('benchpress_app', 'alembic_version',"
                " 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE')"
            )
        )

    assert allowed is False


@pytest.mark.usefixtures("migrated")
async def test_security_definer_functions_are_not_executable_by_public(
    app_engine: AsyncEngine,
) -> None:
    async with app_engine.connect() as conn:
        exposed = (
            await conn.scalars(
                text(
                    """
                    select p.oid::regprocedure::text
                    from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                    where n.nspname = 'public' and p.prosecdef
                      and has_function_privilege('public', p.oid, 'EXECUTE')
                    """
                )
            )
        ).all()

    assert exposed == []


async def test_negative_control_superuser_sees_every_tenant(
    world: World, app_engine: AsyncEngine, superuser_database_url: str
) -> None:
    """Proves the RLS tests are meaningful: run as a superuser they would see everything."""
    count = select(func.count()).select_from(Organization)
    superuser = create_engine(superuser_database_url)
    try:
        async with superuser.connect() as conn:
            assert await conn.scalar(count) == 2
    finally:
        await superuser.dispose()

    async with app_engine.connect() as conn:
        assert await conn.scalar(count) == 0
