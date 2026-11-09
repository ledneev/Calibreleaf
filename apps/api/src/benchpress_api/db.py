from collections.abc import AsyncIterator
from typing import cast

from fastapi import Request
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

# Deterministic constraint names, so Alembic autogenerate can diff and drop them.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def create_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_pre_ping=True)


_ROLE_CHECK = text(
    """
    select r.rolsuper, r.rolbypassrls,
           exists (
               select 1 from pg_class c
               join pg_namespace n on n.oid = c.relnamespace
               where n.nspname = 'public' and c.relowner = r.oid
           ) as owns_relations
    from pg_roles r
    where r.rolname = current_user
    """
)


async def assert_role_subject_to_rls(engine: AsyncEngine) -> None:
    """Refuse to run as a role that row-level security does not apply to (ADR-0004).

    Superusers and BYPASSRLS roles ignore policies; a table owner ignores them unless
    FORCE ROW LEVEL SECURITY is set. Any of these would silently disable tenant isolation.
    """
    async with engine.connect() as conn:
        row = (await conn.execute(_ROLE_CHECK)).one()
    problems = [
        name
        for name, flag in (
            ("superuser", row.rolsuper),
            ("BYPASSRLS", row.rolbypassrls),
            ("owner of relations in schema public", row.owns_relations),
        )
        if flag
    ]
    if problems:
        raise RuntimeError(
            "Database role is not subject to row-level security: " + ", ".join(problems)
        )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, closed afterwards."""
    session_factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    async with session_factory() as session:
        yield session
