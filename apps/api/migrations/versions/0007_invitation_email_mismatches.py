"""invitations: count wrong e-mails per invitation

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-19 10:00:00.000000

A new column on a table that already has RLS (0004): the policies cover every column, so
nothing else changes. Existing rows start at zero.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "invitations",
        sa.Column("email_mismatches", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_invitations_email_mismatches_non_negative"),
        "invitations",
        "email_mismatches >= 0",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        op.f("ck_invitations_email_mismatches_non_negative"), "invitations", type_="check"
    )
    op.drop_column("invitations", "email_mismatches")
