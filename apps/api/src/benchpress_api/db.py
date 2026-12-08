import uuid
from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy import Connection, MetaData, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, SessionTransaction

from benchpress_api.security.csrf import SAFE_METHODS

# Deterministic constraint names, so Alembic autogenerate can diff and drop them.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


async def lock_org(conn: AsyncSession | AsyncConnection, org_id: uuid.UUID) -> None:
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:org, 0))"), {"org": str(org_id)}
    )


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def create_engine(
    url: str, *, pool_size: int = 5, max_overflow: int = 10, pool_timeout: float = 30.0
) -> AsyncEngine:
    return create_async_engine(
        url,
        pool_pre_ping=True,
        # Error messages and logs never include bound values: they carry e-mails,
        # password hashes and token hashes.
        hide_parameters=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
    )


# Over the current role and every role it is a member of (pg_has_role includes the role
# itself): a granted role can be assumed with SET ROLE or inherited, so membership in an
# owner or BYPASSRLS role is as bad as being one.
_ROLE_CHECK = text(
    """
    select coalesce(bool_or(g.rolsuper), false) as rolsuper,
           coalesce(bool_or(g.rolbypassrls), false) as rolbypassrls,
           coalesce(bool_or(exists (
               select 1 from pg_class c
               join pg_namespace n on n.oid = c.relnamespace
               where n.nspname = 'public' and c.relowner = g.oid
           )), false) as owns_relations
    from pg_roles g
    where pg_has_role(current_user, g.oid, 'MEMBER')
    """
)


async def assert_role_subject_to_rls(engine: AsyncEngine) -> None:
    """Refuse to run as a role that row-level security does not apply to (ADR-0004).

    Superusers and BYPASSRLS roles ignore policies; a table owner ignores them unless
    FORCE ROW LEVEL SECURITY is set, and can drop policies or the FORCE flag. Any of
    these, directly or through role membership, would silently disable tenant isolation.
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


# Keys in Session.info of a request session (see get_session).
PENDING_SETTINGS = "benchpress.pending_settings"  # dict: set_config name -> value
CONNECTED = "benchpress.connected"
_READ_ONLY = "benchpress.read_only"

SET_LOCAL = text("select set_config(:name, :value, true)")


def _on_begin(session: Session, _transaction: SessionTransaction, connection: Connection) -> None:
    """Runs when the request transaction actually takes a pooled connection."""
    session.info[CONNECTED] = True
    if session.info.get(_READ_ONLY):
        # Must be the first statement of the transaction.
        connection.execute(text("SET TRANSACTION READ ONLY"))
    pending: dict[str, str] = session.info.get(PENDING_SETTINGS, {})
    for name, value in pending.items():
        connection.execute(SET_LOCAL, {"name": name, "value": value})
    pending.clear()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session and one transaction per request, committed when the handler returns.

    Use it through `DbSession`, never `Depends(get_session)` directly. Services must not
    commit: tenant context is set with `set_config(..., is_local => true)` and a commit
    mid-request would silently drop it (ADR-0004).

    The transaction takes a pooled connection only at its first statement; READ ONLY
    and tenant context recorded before that are applied then (`_on_begin`). Until that
    point the request holds no connection, so short auxiliary transactions (session
    lookup, rate limit) never overlap it: a request holds at most one connection at a
    time, and concurrent requests cannot exhaust the pool by waiting for a second one.
    """
    session_factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    async with session_factory() as session, session.begin():
        # GET never changes state (ADR-0004); Postgres enforces it, not only a test.
        session.info[_READ_ONLY] = request.method in SAFE_METHODS
        session.info[PENDING_SETTINGS] = {}
        event.listen(session.sync_session, "after_begin", _on_begin)
        yield session


# scope="function" makes FastAPI run the commit before sending the response. With the
# default request scope it runs after, so a failed commit would follow a 200 already sent.
DbSession = Annotated[AsyncSession, Depends(get_session, scope="function")]


async def get_read_only_session(db: DbSession) -> AsyncSession:
    """The request transaction, READ ONLY although the method is unsafe.

    For a POST that only reads, used to keep a secret out of the URL (invitation
    preview). Postgres then rejects any write, as for GET.
    """
    if db.info.get(CONNECTED):
        raise RuntimeError("the request transaction has already started")
    db.info[_READ_ONLY] = True
    return db


ReadOnlySession = Annotated[AsyncSession, Depends(get_read_only_session)]


def violated_constraint(exc: IntegrityError) -> object:
    # The asyncpg exception (cause of the DBAPI one) names the constraint; matching the
    # message text would break with a different server language or wording.
    return getattr(getattr(exc.orig, "__cause__", None), "constraint_name", None)
