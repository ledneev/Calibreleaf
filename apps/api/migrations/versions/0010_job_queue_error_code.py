"""Persist the failure reason when the worker cannot find the target cell.

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("job_queue", sa.Column("error_code", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_job_queue_error_code"),
        "job_queue",
        "error_code IS NULL OR (state = 'failed' AND error_code = 'target_missing')",
    )
    op.execute("GRANT UPDATE (error_code) ON job_queue TO benchpress_worker")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (error_code) ON job_queue FROM benchpress_worker")
    op.drop_constraint(op.f("ck_job_queue_error_code"), "job_queue", type_="check")
    # Downgrade preserves existing jobs and removes their recorded failure reasons.
    op.drop_column("job_queue", "error_code")
