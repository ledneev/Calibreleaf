"""Index the project history's stable newest-first cursor.

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

INDEX = "ix_experiments_project_history"


def upgrade() -> None:
    op.create_index(
        INDEX,
        "experiments",
        ["org_id", "project_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )


def downgrade() -> None:
    op.drop_index(INDEX, table_name="experiments")
