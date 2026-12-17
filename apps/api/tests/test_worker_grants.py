"""Privileges of the worker and the app on the run tables, and the job queue (ADR-0003).

The grant tests compare the catalog's ACLs (relacl, attacl) with the ADR-0003 table
exactly: an extra grant fails as much as a missing one. information_schema is not used:
it spreads a table-level grant over every column, so exactness would be lost.
"""

import uuid

import pytest
from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api.models import Job

from world import SET_ORG, Run, World, seed_run

pytestmark = pytest.mark.anyio

Sessions = async_sessionmaker[AsyncSession]

NEW_TABLES = (
    "check_results",
    "experiment_checks",
    "budget_ledger",
    "budget_pools",
    "experiment_cells",
    "experiments",
    "job_queue",
    "prompt_versions",
    "prompts",
    "provider_key_events",
    "provider_keys",
    "results",
)

# ADR-0003, "Grants": table-level privileges ...
WORKER_TABLE_GRANTS = {
    ("check_results", "SELECT"),
    ("check_results", "INSERT"),
    ("experiment_checks", "SELECT"),
    ("budget_ledger", "SELECT"),
    ("dataset_items", "SELECT"),
    ("experiment_cells", "SELECT"),
    ("experiments", "SELECT"),
    ("job_queue", "DELETE"),
    ("job_queue", "SELECT"),
    ("prompt_versions", "SELECT"),
    ("provider_key_events", "SELECT"),
    ("provider_key_events", "INSERT"),
    ("results", "INSERT"),
    ("results", "SELECT"),
}
# ... and column-level UPDATE (no key columns: a row cannot move to another cell or org).
LEDGER_COLUMNS = [
    "org_id",
    "kind",
    "subtype",
    "amount_usd",
    "reservation_id",
    "experiment_id",
    "cell_id",
    "result_id",
    "generation",
    "result_status",
    "basis",
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "reasoning_tokens",
]
FINANCIAL_RESULTS = [
    "row_estimate_usd",
    "estimated_input_tokens",
    "cost_usd",
    "cost_basis",
    "cached_input_tokens",
    "reasoning_tokens",
    "network_retries",
    "refusal_retries",
    "wait_seconds",
    "key_id_used",
    "key_revision_used",
    "next_attempt_at",
    "http_status",
    "empty_truncated",
    "timings",
]

WORKER_COLUMN_GRANTS = {
    ("provider_keys", "last_used_at", "SELECT"),
    *(("budget_ledger", col, "INSERT") for col in LEDGER_COLUMNS),
    *(("results", col, "UPDATE") for col in FINANCIAL_RESULTS),
    *(
        ("job_queue", column, "UPDATE")
        for column in ("attempts", "claim_token", "error_code", "lease_until", "run_after", "state")
    ),
    *(
        ("provider_keys", column, "SELECT")
        for column in (
            "id",
            "org_id",
            "provider",
            "revision",
            "status",
            "ciphertext",
            "nonce",
            "wrapped_dek",
            "dek_nonce",
            "kek_version",
        )
    ),
    *(
        ("provider_keys", column, "UPDATE")
        for column in ("status", "last_used_at", "last_error_code")
    ),
    *(("experiments", column, "UPDATE") for column in ("finished_at", "status")),
    *(("experiment_cells", column, "UPDATE") for column in ("error_code", "finished_at", "status")),
    *(
        ("results", column, "UPDATE")
        for column in (
            "attempts",
            "error_code",
            "finish_reason",
            "finished_at",
            "input_tokens",
            "latency_ms",
            "output_text",
            "output_tokens",
            "output_truncated",
            "provider_request_id",
            "started_at",
            "status",
        )
    ),
}
# The app on the new tables: create, read and cancel only; deletes come by cascade.
APP_TABLE_GRANTS_ON_NEW_TABLES = {
    ("check_results", "SELECT"),
    ("experiment_checks", "SELECT"),
    ("experiment_checks", "INSERT"),
    ("budget_pools", "SELECT"),
    ("budget_ledger", "SELECT"),
    ("experiments", "DELETE"),
    ("experiment_cells", "INSERT"),
    ("experiment_cells", "SELECT"),
    ("experiments", "INSERT"),
    ("experiments", "SELECT"),
    ("prompt_versions", "INSERT"),
    ("prompt_versions", "SELECT"),
    ("prompts", "INSERT"),
    ("prompts", "SELECT"),
    ("provider_key_events", "INSERT"),
    *(("provider_keys", privilege) for privilege in ("SELECT", "INSERT", "DELETE")),
    ("results", "SELECT"),
}
APP_COLUMN_GRANTS = {
    ("budget_pools", "created_at", "UPDATE"),
    ("budget_pools", "org_id", "INSERT"),
    *(
        ("budget_ledger", col, "INSERT")
        for col in [
            *LEDGER_COLUMNS,
            "id",
            "actor_user_id",
            "pool_operation_id",
            "pool_revision",
            "snapshot",
        ]
    ),
    *(
        ("provider_keys", column, "UPDATE")
        for column in (
            "last4",
            "revision",
            "status",
            "ciphertext",
            "nonce",
            "wrapped_dek",
            "dek_nonce",
            "kek_version",
            "updated_at",
            "last_used_at",
            "last_error_code",
        )
    ),
    # Enqueue writes only the keys; state, lease and counters keep their defaults.
    ("job_queue", "cell_id", "INSERT"),
    ("job_queue", "id", "INSERT"),
    ("job_queue", "org_id", "INSERT"),
    ("experiment_cells", "finished_at", "UPDATE"),
    ("experiment_cells", "status", "UPDATE"),
    ("experiments", "finished_at", "UPDATE"),
    ("experiments", "status", "UPDATE"),
}

_TABLE_ACL = text(
    """
    select c.relname, a.privilege_type
    from pg_class c
    join pg_namespace n on n.oid = c.relnamespace
    cross join lateral aclexplode(c.relacl) a
    where n.nspname = 'public' and c.relkind in ('r', 'p')
      and a.grantee = to_regrole(:role)
    """
)
_COLUMN_ACL = text(
    """
    select c.relname, att.attname, a.privilege_type
    from pg_attribute att
    join pg_class c on c.oid = att.attrelid
    join pg_namespace n on n.oid = c.relnamespace
    cross join lateral aclexplode(att.attacl) a
    where n.nspname = 'public' and c.relkind in ('r', 'p') and not att.attisdropped
      and a.grantee = to_regrole(:role)
    """
)


async def _acl(engine: AsyncEngine, role: str) -> tuple[set[tuple[str, str]], set[tuple[str, ...]]]:
    async with engine.connect() as conn:
        tables = {(r[0], r[1]) for r in (await conn.execute(_TABLE_ACL, {"role": role})).all()}
        columns = {tuple(r) for r in (await conn.execute(_COLUMN_ACL, {"role": role})).all()}
    return tables, columns


@pytest.mark.usefixtures("migrated")
async def test_worker_has_exactly_the_adr_0003_grants(app_engine: AsyncEngine) -> None:
    tables, columns = await _acl(app_engine, "benchpress_worker")

    assert tables == WORKER_TABLE_GRANTS
    assert columns == WORKER_COLUMN_GRANTS


@pytest.mark.usefixtures("migrated")
async def test_app_has_only_create_read_and_cancel_on_the_run_tables(
    app_engine: AsyncEngine,
) -> None:
    tables, columns = await _acl(app_engine, "benchpress_app")

    assert {t for t in tables if t[0] in NEW_TABLES} == APP_TABLE_GRANTS_ON_NEW_TABLES
    assert columns == APP_COLUMN_GRANTS


@pytest.mark.usefixtures("migrated")
async def test_public_holds_no_rights_on_tables_sequences_or_functions(
    app_engine: AsyncEngine,
) -> None:
    """A grant to PUBLIC would reach the worker without appearing under its name."""
    async with app_engine.connect() as conn:
        leaks = (
            await conn.execute(
                text(
                    """
                    select c.relname from pg_class c
                    join pg_namespace n on n.oid = c.relnamespace
                    cross join lateral aclexplode(c.relacl) a
                    where n.nspname = 'public' and a.grantee = 0
                    union all
                    select p.proname from pg_proc p
                    join pg_namespace n on n.oid = p.pronamespace
                    cross join lateral aclexplode(p.proacl) a
                    where n.nspname = 'public' and a.grantee = 0
                    """
                )
            )
        ).all()

    assert leaks == []


@pytest.mark.usefixtures("migrated")
async def test_worker_holds_no_sequence_or_function_rights(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        rights = (
            await conn.execute(
                text(
                    """
                    select c.relname from pg_class c
                    join pg_namespace n on n.oid = c.relnamespace
                    cross join lateral aclexplode(c.relacl) a
                    where n.nspname = 'public' and c.relkind = 'S'
                      and a.grantee = to_regrole('benchpress_worker')
                    union all
                    select p.proname from pg_proc p
                    join pg_namespace n on n.oid = p.pronamespace
                    cross join lateral aclexplode(p.proacl) a
                    where n.nspname = 'public' and a.grantee = to_regrole('benchpress_worker')
                    """
                )
            )
        ).all()

    assert rights == []


@pytest.mark.usefixtures("migrated")
@pytest.mark.parametrize(
    "table",
    [
        "budget_pools",
        "alembic_version",
        "datasets",
        "invitations",
        "login_attempts",
        "memberships",
        "organizations",
        "projects",
        "prompts",
        "sessions",
        "users",
    ],
)
async def test_worker_cannot_read_tables_outside_its_job(
    worker_engine: AsyncEngine, table: str
) -> None:
    """Behaviour, not only the catalog: no right reaches the worker by any path."""
    async with worker_engine.connect() as conn:
        with pytest.raises(ProgrammingError, match="permission denied"):
            # Table names come from the list above, not from input.
            await conn.execute(text(f"select 1 from {table} limit 1"))


@pytest.mark.usefixtures("migrated")
async def test_job_queue_has_exactly_the_adr_0003_policies(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    select policyname, cmd, roles::text[], permissive, qual, with_check
                    from pg_policies where schemaname = 'public' and tablename = 'job_queue'
                    order by policyname
                    """
                )
            )
        ).all()

    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [
        ("job_queue_enqueue", "INSERT", ["benchpress_app"], "PERMISSIVE"),
        ("job_queue_worker_delete", "DELETE", ["benchpress_worker"], "PERMISSIVE"),
        ("job_queue_worker_select", "SELECT", ["benchpress_worker"], "PERMISSIVE"),
        ("job_queue_worker_update", "UPDATE", ["benchpress_worker"], "PERMISSIVE"),
    ]
    enqueue, *worker = rows
    assert enqueue.qual is None
    assert "current_setting('app.org_id'" in enqueue.with_check
    assert all(r.qual == "true" for r in worker)


# --- the app and the job queue ---------------------------------------------------------


@pytest.fixture
async def run_a(world: World, app_sessions: Sessions) -> Run:
    return await seed_run(app_sessions, world.org_a, world.alice)


@pytest.mark.parametrize(
    "statement",
    [
        "select id from job_queue",
        "update job_queue set state = 'done'",
        "delete from job_queue",
    ],
)
async def test_the_app_cannot_read_or_change_the_job_queue(
    run_a: Run, app_sessions: Sessions, statement: str
) -> None:
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(run_a.org_id)})
        with pytest.raises(ProgrammingError, match="permission denied"):
            await s.execute(text(statement))


async def test_the_app_enqueues_only_for_its_own_organization(
    world: World, run_a: Run, app_sessions: Sessions
) -> None:
    # A job for org A's cell, inserted in org B's context: refused by the policy's check
    # before the foreign key is even looked at.
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(world.org_b)})
        with pytest.raises(ProgrammingError, match="row-level security"):
            await s.execute(
                insert(Job).values(id=uuid.uuid4(), org_id=world.org_a, cell_id=run_a.cell)
            )


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("state", "'done'"),
        ("claim_token", "7"),
        ("lease_until", "now()"),
        ("attempts", "2"),
        ("run_after", "now() + interval '1 day'"),
        ("error_code", "'target_missing'"),
    ],
)
async def test_the_app_enqueues_only_the_key_columns(
    run_a: Run, app_sessions: Sessions, worker_engine: AsyncEngine, column: str, value: str
) -> None:
    """A job the app inserts always starts as the defaults make it: queued, no lease, no
    claims. An explicit value for any other column is refused."""
    async with worker_engine.begin() as conn:
        await conn.execute(update(Job).where(Job.id == run_a.job).values(state="done"))
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(run_a.org_id)})
        with pytest.raises(ProgrammingError, match="permission denied"):
            # Column and value come from the parameter list above, not from input.
            await s.execute(
                text(
                    f"insert into job_queue (id, org_id, cell_id, {column})"
                    f" values (:id, :org, :cell, {value})"
                ),
                {"id": uuid.uuid4(), "org": run_a.org_id, "cell": run_a.cell},
            )


async def test_a_cell_has_at_most_one_active_job(
    run_a: Run, app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    """The partial unique index works without SELECT for the app, and a finished job does
    not block enqueuing the same cell again (a later manual retry)."""
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(run_a.org_id)})
        with pytest.raises(IntegrityError, match="uq_job_queue_cell_id_active"):
            await s.execute(
                insert(Job).values(id=uuid.uuid4(), org_id=run_a.org_id, cell_id=run_a.cell)
            )

    async with worker_engine.begin() as conn:
        await conn.execute(update(Job).where(Job.id == run_a.job).values(state="done"))

    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(run_a.org_id)})
        await s.execute(
            insert(Job).values(id=uuid.uuid4(), org_id=run_a.org_id, cell_id=run_a.cell)
        )

    async with worker_engine.connect() as conn:
        states = sorted((await conn.scalars(select(Job.state))).all())
    assert states == ["done", "queued"]


@pytest.mark.parametrize("state", ["queued", "running", "done"])
async def test_job_failure_reason_requires_failed_state(
    run_a: Run, worker_engine: AsyncEngine, state: str
) -> None:
    with pytest.raises(IntegrityError, match="ck_job_queue_error_code"):
        async with worker_engine.begin() as conn:
            await conn.execute(
                update(Job)
                .where(Job.id == run_a.job)
                .values(state=state, error_code="target_missing")
            )


async def test_worker_stores_only_target_missing_as_job_failure_reason(
    run_a: Run, worker_engine: AsyncEngine
) -> None:
    async with worker_engine.begin() as conn:
        assert await conn.scalar(select(Job.error_code).where(Job.id == run_a.job)) is None
        await conn.execute(
            update(Job)
            .where(Job.id == run_a.job)
            .values(state="failed", error_code="target_missing")
        )

    with pytest.raises(IntegrityError, match="ck_job_queue_error_code"):
        async with worker_engine.begin() as conn:
            await conn.execute(
                update(Job).where(Job.id == run_a.job).values(error_code="job_attempts_exhausted")
            )

    async with worker_engine.connect() as conn:
        row = (
            await conn.execute(select(Job.state, Job.error_code).where(Job.id == run_a.job))
        ).one()
    assert tuple(row) == ("failed", "target_missing")


async def test_on_conflict_do_nothing_works_for_the_app_without_select(
    run_a: Run, app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    """Settles ADR-0003's open question: the conflicting insert is skipped, no SELECT is
    needed. The enqueue code does not rely on it (each create makes a new cell)."""
    async with app_sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(run_a.org_id)})
        await s.execute(
            text(
                "insert into job_queue (id, org_id, cell_id) values (:id, :org, :cell)"
                " on conflict do nothing"
            ),
            {"id": uuid.uuid4(), "org": run_a.org_id, "cell": run_a.cell},
        )

    async with worker_engine.connect() as conn:
        assert (await conn.scalars(select(Job.id))).all() == [run_a.job]
