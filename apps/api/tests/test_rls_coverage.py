"""Every table is either explicitly non-tenant or protected by RLS (ADR-0004).

Classification is by an explicit exception list, not by an org_id column: the column
check would miss organizations (keyed by id), and a new table nobody classified must
fail CI instead of slipping through.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated")]

# Tables that do not belong to an organization; access goes through the auth layer.
NON_TENANT = frozenset({"alembic_version", "login_attempts", "sessions", "users"})

_TABLES = text(
    """
    select c.relname as name,
           c.relrowsecurity as enabled,
           c.relforcerowsecurity as forced,
           (select count(*) from pg_policies p
             where p.schemaname = 'public' and p.tablename = c.relname) as policies
    from pg_class c
    join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public' and c.relkind in ('r', 'p')
    order by c.relname
    """
)


async def test_every_table_is_classified_and_tenant_tables_have_rls(
    app_engine: AsyncEngine,
) -> None:
    async with app_engine.connect() as conn:
        tables = (await conn.execute(_TABLES)).all()

    unprotected = [
        f"{t.name} (enable={t.enabled}, force={t.forced}, policies={t.policies})"
        for t in tables
        if t.name not in NON_TENANT and not (t.enabled and t.forced and t.policies > 0)
    ]
    assert not unprotected, (
        "Tables without ENABLE + FORCE ROW LEVEL SECURITY and a policy. Add them in the "
        f"same migration, or list the table in NON_TENANT if it is not tenant data: {unprotected}"
    )

    missing = NON_TENANT - {t.name for t in tables}
    assert not missing, f"NON_TENANT lists tables that do not exist: {sorted(missing)}"
