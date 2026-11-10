"""datasets and dataset items

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-10 11:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "datasets",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("columns", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_datasets_created_by_users"),
            ondelete="SET NULL",
        ),
        # Composite: a dataset cannot point at a project of another organization.
        sa.ForeignKeyConstraint(
            ["org_id", "project_id"],
            ["projects.org_id", "projects.id"],
            name=op.f("fk_datasets_org_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_datasets")),
        sa.UniqueConstraint("org_id", "id", name=op.f("uq_datasets_org_id")),
    )
    op.create_index(
        "uq_datasets_org_id_project_id_name",
        "datasets",
        ["org_id", "project_id", sa.literal_column("lower(name)")],
        unique=True,
    )
    op.create_table(
        "dataset_items",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        # Composite: an item cannot be attached to a dataset of another organization.
        sa.ForeignKeyConstraint(
            ["org_id", "dataset_id"],
            ["datasets.org_id", "datasets.id"],
            name=op.f("fk_dataset_items_org_id_datasets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("dataset_id", "idx", name=op.f("pk_dataset_items")),
    )

    # Row-level security, written by hand (ADR-0004): every table its own org_id policy.
    op.execute("ALTER TABLE datasets ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE datasets FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE dataset_items ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE dataset_items FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY datasets_tenant ON datasets
        USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
        """
    )
    op.execute(
        """
        CREATE POLICY dataset_items_tenant ON dataset_items
        USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
        WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP POLICY dataset_items_tenant ON dataset_items")
    op.execute("DROP POLICY datasets_tenant ON datasets")
    op.drop_table("dataset_items")
    op.drop_index("uq_datasets_org_id_project_id_name", table_name="datasets")
    op.drop_table("datasets")
