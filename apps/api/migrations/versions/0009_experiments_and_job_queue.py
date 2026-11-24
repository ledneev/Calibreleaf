"""prompts, experiments, cells, results and the job queue

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-25 11:00:00.000000

ADR-0003 (job_queue, variant 5; worker grants) and ADR-0008 section 4 (entities). Every
table keeps its own org_id, references its parent through a composite key, and has
ENABLE + FORCE ROW LEVEL SECURITY with its policy in this migration (ADR-0004).

Rights are narrowed from the default privileges of docker/postgres/init (full DML for the
app on every new table): rows of results and statuses are written only by the worker under
its ownership fence, except a cancel, so the app keeps only what the API does. The worker
gets only the rights in the ADR-0003 table, explicitly, column by column where it updates.
Deletes happen only by cascade from projects, which runs as the table owner.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT = "org_id = nullif(current_setting('app.org_id', true), '')::uuid"
TENANT_TABLES = ("prompts", "prompt_versions", "experiments", "experiment_cells", "results")

EXPERIMENT_STATUSES = (
    "'draft', 'queued', 'running', 'cancelling', 'cancelled', 'completed', "
    "'completed_with_errors', 'failed'"
)
CELL_STATUSES = "'queued', 'running', 'completed', 'completed_with_errors', 'failed', 'cancelled'"
RESULT_STATUSES = "'pending', 'running', 'succeeded', 'failed', 'unknown', 'cancelled', 'not_run'"
CELL_ERROR_CODES = (
    "'job_attempts_exhausted', 'model_unavailable', 'provider_limit_wait_too_long', "
    "'request_refused_by_provider'"
)
RESULT_ERROR_CODES = "'provider_unavailable', 'rate_limited', 'request_refused_by_provider'"

# Columns of results the worker writes after inserting a row (no key columns).
RESULT_WORKER_COLUMNS = (
    "status, attempts, output_text, output_truncated, finish_reason, input_tokens, "
    "output_tokens, latency_ms, provider_request_id, error_code, started_at, finished_at"
)


def _created_by(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["created_by"], ["users.id"], name=op.f(f"fk_{table}_created_by_users"), ondelete="SET NULL"
    )


def upgrade() -> None:
    """Upgrade schema."""
    # The worker role comes from docker/postgres/init, which runs only on an empty volume.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'benchpress_worker') THEN
                RAISE EXCEPTION 'role benchpress_worker is missing: the database volume '
                    'predates it. Run docker compose down -v (wipes local data) and up again.';
            END IF;
        END
        $$
        """
    )

    op.create_table(
        "prompts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        _created_by("prompts"),
        sa.ForeignKeyConstraint(
            ["org_id", "project_id"],
            ["projects.org_id", "projects.id"],
            name=op.f("fk_prompts_org_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prompts")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_prompts_org_id")),
    )
    op.create_index("ix_prompts_org_id_project_id", "prompts", ["org_id", "project_id"])

    op.create_table(
        "prompt_versions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("prompt_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("system", sa.Text(), nullable=False),
        sa.Column("user_template", sa.Text(), nullable=False),
        sa.Column("variables", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        _created_by("prompt_versions"),
        sa.ForeignKeyConstraint(
            ["org_id", "prompt_id"],
            ["prompts.org_id", "prompts.id"],
            name=op.f("fk_prompt_versions_org_id_prompts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prompt_versions")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_prompt_versions_org_id")),
        sa.UniqueConstraint("prompt_id", "version", name=op.f("uq_prompt_versions_prompt_id")),
    )

    op.create_table(
        "experiments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            f"status IN ({EXPERIMENT_STATUSES})", name=op.f("ck_experiments_status")
        ),
        _created_by("experiments"),
        sa.ForeignKeyConstraint(
            ["org_id", "project_id"],
            ["projects.org_id", "projects.id"],
            name=op.f("fk_experiments_org_id_projects"),
            ondelete="CASCADE",
        ),
        # Contract: CASCADE only so that deleting a project never depends on the order in
        # which its cascades fire (NO ACTION could fail on rows the same statement deletes).
        # Protection is in the service: services/datasets.py `delete` is the only code path
        # that deletes a dataset, and it locks the dataset row and refuses with
        # dataset_in_use while an experiment uses it (tests/test_experiments.py).
        sa.ForeignKeyConstraint(
            ["org_id", "dataset_id"],
            ["datasets.org_id", "datasets.id"],
            name=op.f("fk_experiments_org_id_datasets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiments")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_experiments_org_id")),
    )
    op.create_index("ix_experiments_org_id_project_id", "experiments", ["org_id", "project_id"])
    op.create_index("ix_experiments_org_id_dataset_id", "experiments", ["org_id", "dataset_id"])

    # That a cell's prompt version and an experiment's dataset belong to the experiment's
    # project is checked by the service: the keys only guarantee the same organization.
    op.create_table(
        "experiment_cells",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("experiment_id", sa.Uuid(), nullable=False),
        sa.Column("prompt_version_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("max_output_tokens", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"status IN ({CELL_STATUSES})", name=op.f("ck_experiment_cells_status")),
        sa.CheckConstraint(
            f"error_code IN ({CELL_ERROR_CODES})", name=op.f("ck_experiment_cells_error_code")
        ),
        sa.CheckConstraint("max_output_tokens > 0", name=op.f("ck_experiment_cells_max_output")),
        sa.ForeignKeyConstraint(
            ["org_id", "experiment_id"],
            ["experiments.org_id", "experiments.id"],
            name=op.f("fk_experiment_cells_org_id_experiments"),
            ondelete="CASCADE",
        ),
        # CASCADE for the same reason as experiments -> datasets: prompt versions are only
        # deleted by the project cascade, and NO ACTION could depend on cascade order.
        sa.ForeignKeyConstraint(
            ["org_id", "prompt_version_id"],
            ["prompt_versions.org_id", "prompt_versions.id"],
            name=op.f("fk_experiment_cells_org_id_prompt_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_experiment_cells")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_experiment_cells_org_id")),
    )
    op.create_index(
        "ix_experiment_cells_org_id_experiment_id",
        "experiment_cells",
        ["org_id", "experiment_id"],
    )
    op.create_index(
        "ix_experiment_cells_org_id_prompt_version_id",
        "experiment_cells",
        ["org_id", "prompt_version_id"],
    )

    op.create_table(
        "results",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("cell_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("item_idx", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_text", sa.Text(), nullable=True),
        sa.Column(
            "output_truncated", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("finish_reason", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("provider_request_id", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"status IN ({RESULT_STATUSES})", name=op.f("ck_results_status")),
        sa.CheckConstraint(
            f"error_code IN ({RESULT_ERROR_CODES})", name=op.f("ck_results_error_code")
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "cell_id"],
            ["experiment_cells.org_id", "experiment_cells.id"],
            name=op.f("fk_results_org_id_experiment_cells"),
            ondelete="CASCADE",
        ),
        # CASCADE: see experiments -> datasets (the service refuses a direct dataset delete).
        sa.ForeignKeyConstraint(
            ["org_id", "dataset_id"],
            ["datasets.org_id", "datasets.id"],
            name=op.f("fk_results_org_id_datasets"),
            ondelete="CASCADE",
        ),
        # (dataset_id, item_idx) alone: the dataset is already tied to org_id above.
        sa.ForeignKeyConstraint(
            ["dataset_id", "item_idx"],
            ["dataset_items.dataset_id", "dataset_items.idx"],
            name=op.f("fk_results_dataset_id_dataset_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_results")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_results_org_id")),
        sa.UniqueConstraint("cell_id", "dataset_id", "item_idx", name=op.f("uq_results_cell_id")),
    )
    # Serves the foreign-key checks and cascades from dataset_items.
    op.create_index("ix_results_dataset_id_item_idx", "results", ["dataset_id", "item_idx"])
    op.create_index(
        "ix_results_cell_id_status_item_idx", "results", ["cell_id", "status", "item_idx"]
    )

    op.create_table(
        "job_queue",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("cell_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.Text(), server_default="queued", nullable=False),
        sa.Column(
            "run_after", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("claim_token", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'done', 'failed')", name=op.f("ck_job_queue_state")
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "cell_id"],
            ["experiment_cells.org_id", "experiment_cells.id"],
            name=op.f("fk_job_queue_org_id_experiment_cells"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_queue")),
    )
    op.create_index(
        "uq_job_queue_cell_id_active",
        "job_queue",
        ["cell_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued', 'running')"),
    )
    op.create_index("ix_job_queue_state_created_at", "job_queue", ["state", "created_at"])
    op.create_index("ix_job_queue_org_id_cell_id", "job_queue", ["org_id", "cell_id"])

    # Row-level security (ADR-0004): the tenant policy on every tenant table.
    for table in (*TENANT_TABLES, "job_queue"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    for table in TENANT_TABLES:
        op.execute(
            f"CREATE POLICY {table}_tenant ON {table} USING ({TENANT}) WITH CHECK ({TENANT})"
        )

    # job_queue (ADR-0003, variant 5): no tenant data, so the worker sees every
    # organization's jobs (the documented exception to "policies filter by organization");
    # the app may only insert rows of its own organization and never read them back.
    op.execute(
        f"CREATE POLICY job_queue_enqueue ON job_queue FOR INSERT TO benchpress_app "
        f"WITH CHECK ({TENANT})"
    )
    op.execute(
        "CREATE POLICY job_queue_worker_select ON job_queue FOR SELECT TO benchpress_worker "
        "USING (true)"
    )
    op.execute(
        "CREATE POLICY job_queue_worker_update ON job_queue FOR UPDATE TO benchpress_worker "
        "USING (true)"
    )
    op.execute(
        "CREATE POLICY job_queue_worker_delete ON job_queue FOR DELETE TO benchpress_worker "
        "USING (true)"
    )

    # The app: only what the API does (create, read, cancel). A table-level REVOKE first,
    # since a column-level REVOKE would not undo the table-level default grant.
    op.execute("REVOKE ALL ON job_queue FROM benchpress_app")
    # Only the key columns: state, lease, counters and run_after keep their defaults, so an
    # API bug cannot enqueue a job that looks claimed, finished or delayed.
    op.execute("GRANT INSERT (id, org_id, cell_id) ON job_queue TO benchpress_app")
    op.execute("REVOKE UPDATE, DELETE ON prompts, prompt_versions FROM benchpress_app")
    op.execute("REVOKE UPDATE, DELETE ON experiments, experiment_cells FROM benchpress_app")
    op.execute(
        "GRANT UPDATE (status, finished_at) ON experiments, experiment_cells TO benchpress_app"
    )
    op.execute("REVOKE INSERT, UPDATE, DELETE ON results FROM benchpress_app")

    # The worker: the ADR-0003 table, explicitly (it has no default privileges).
    op.execute("GRANT SELECT, DELETE ON job_queue TO benchpress_worker")
    op.execute(
        "GRANT UPDATE (state, run_after, lease_until, attempts, claim_token) "
        "ON job_queue TO benchpress_worker"
    )
    op.execute("GRANT SELECT ON experiments TO benchpress_worker")
    op.execute("GRANT UPDATE (status, finished_at) ON experiments TO benchpress_worker")
    op.execute("GRANT SELECT ON experiment_cells TO benchpress_worker")
    op.execute(
        "GRANT UPDATE (status, finished_at, error_code) ON experiment_cells TO benchpress_worker"
    )
    op.execute("GRANT SELECT, INSERT ON results TO benchpress_worker")
    op.execute(f"GRANT UPDATE ({RESULT_WORKER_COLUMNS}) ON results TO benchpress_worker")
    op.execute("GRANT SELECT ON prompt_versions TO benchpress_worker")
    op.execute("GRANT SELECT ON dataset_items TO benchpress_worker")


def downgrade() -> None:
    """Downgrade schema. Drops every experiment, result and queued job (data loss)."""
    # dataset_items is older than this migration: its grant is not dropped with a table.
    op.execute("REVOKE SELECT ON dataset_items FROM benchpress_worker")
    # Tables are dropped with their policies, grants and indexes.
    op.drop_table("job_queue")
    op.drop_table("results")
    op.drop_table("experiment_cells")
    op.drop_table("experiments")
    op.drop_table("prompt_versions")
    op.drop_table("prompts")
