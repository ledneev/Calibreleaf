"""no temporary tables for PUBLIC

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-25 10:00:00.000000

ADR-0003: none of our roles needs temporary tables, and a temporary table can shadow a
real one for a query that does not pin `search_path`. By default `TEMP` on a database is
granted to PUBLIC. The migrations role owns the database (docker/postgres/init), which is
what allows it to revoke this.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # The database name is not known in advance; %I quotes it as an identifier.
    op.execute(
        """
        DO $$
        BEGIN
            EXECUTE format('REVOKE TEMP ON DATABASE %I FROM PUBLIC', current_database());
        END
        $$
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        """
        DO $$
        BEGIN
            EXECUTE format('GRANT TEMP ON DATABASE %I TO PUBLIC', current_database());
        END
        $$
        """
    )
