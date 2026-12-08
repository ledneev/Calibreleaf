"""Add tenant-scoped provider key envelopes and append-only key history.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT = "org_id = nullif(current_setting('app.org_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table(
        "provider_keys",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("last4", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("wrapped_dek", sa.LargeBinary(), nullable=False),
        sa.Column("dek_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("kek_version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.Text()),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        # Historical actor IDs must survive deletion from the global users table.
        sa.UniqueConstraint("org_id", "provider", name="uq_provider_keys_org_id_provider"),
        sa.CheckConstraint("provider = 'groq' AND label = 'Groq'", name="provider_label"),
        sa.CheckConstraint("length(last4) = 4", name="last4"),
        sa.CheckConstraint("revision > 0", name="revision"),
        sa.CheckConstraint("status IN ('valid', 'unverified', 'invalid')", name="status"),
        sa.CheckConstraint("octet_length(ciphertext) BETWEEN 21 AND 528", name="ciphertext"),
        sa.CheckConstraint(
            "octet_length(nonce) = 12 AND octet_length(dek_nonce) = 12"
            " AND octet_length(wrapped_dek) = 48 AND kek_version > 0",
            name="envelope",
        ),
        sa.CheckConstraint(
            "last_error_code IN ('rate_limited', 'provider_unavailable', 'provider_timeout',"
            " 'provider_network_error', 'provider_key_rejected')",
            name="last_error_code",
        ),
    )
    op.create_table(
        "provider_key_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("key_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid()),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("kek_version", sa.Integer()),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        # No user FK: global account deletion must not rewrite tenant audit history.
        sa.CheckConstraint("provider = 'groq'", name="provider"),
        sa.CheckConstraint(
            "event IN ('created', 'replaced', 'deleted', 'verified', 'rejected', 'marked_invalid')",
            name="event",
        ),
        sa.CheckConstraint(
            "(event = 'rejected' AND kek_version IS NULL)"
            " OR (event <> 'rejected' AND kek_version IS NOT NULL AND kek_version > 0)",
            name="kek_version",
        ),
    )
    op.create_index(
        "ix_provider_key_events_org_id_at", "provider_key_events", ["org_id", "at", "id"]
    )
    op.execute("ALTER TABLE provider_keys ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE provider_keys FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY provider_keys_tenant ON provider_keys TO benchpress_app, benchpress_worker"
        f" USING ({TENANT}) WITH CHECK ({TENANT})"
    )
    op.execute("ALTER TABLE provider_key_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE provider_key_events FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY provider_key_events_app_insert ON provider_key_events"
        f" FOR INSERT TO benchpress_app WITH CHECK ({TENANT}"
        " AND actor_user_id = nullif(current_setting('app.user_id', true), '')::uuid"
        " AND EXISTS (SELECT 1 FROM memberships"
        " WHERE memberships.org_id = provider_key_events.org_id"
        " AND memberships.user_id = provider_key_events.actor_user_id))"
    )
    op.execute(
        "CREATE POLICY provider_key_events_worker_select ON provider_key_events"
        f" FOR SELECT TO benchpress_worker USING ({TENANT})"
    )
    op.execute(
        "CREATE POLICY provider_key_events_worker_insert ON provider_key_events"
        f" FOR INSERT TO benchpress_worker WITH CHECK ({TENANT} AND actor_user_id IS NULL)"
    )
    op.execute("REVOKE SELECT, UPDATE, DELETE ON provider_key_events FROM benchpress_app")
    op.execute("REVOKE UPDATE ON provider_keys FROM benchpress_app")
    op.execute(
        "GRANT UPDATE (last4, revision, status, ciphertext, nonce, wrapped_dek, dek_nonce,"
        " kek_version, updated_at, last_used_at, last_error_code)"
        " ON provider_keys TO benchpress_app"
    )
    op.execute(
        "GRANT SELECT (id, org_id, provider, revision, status, ciphertext, nonce,"
        " wrapped_dek, dek_nonce, kek_version), UPDATE (status, last_used_at, last_error_code)"
        " ON provider_keys TO benchpress_worker"
    )
    op.execute("GRANT SELECT, INSERT ON provider_key_events TO benchpress_worker")


def downgrade() -> None:
    # Live envelopes and audit history are lost. Preserve them on a binary rollback.
    op.execute("DROP POLICY provider_key_events_worker_insert ON provider_key_events")
    op.execute("DROP POLICY provider_key_events_worker_select ON provider_key_events")
    op.execute("DROP POLICY provider_key_events_app_insert ON provider_key_events")
    op.execute("DROP POLICY provider_keys_tenant ON provider_keys")
    op.drop_table("provider_key_events")
    op.drop_table("provider_keys")
