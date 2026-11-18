import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, LargeBinary, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from benchpress_api.db import Base


class Invitation(Base):
    """An invitation to join an organization (ADR-0004, "Регистрация: только по приглашениям").

    Tenant-scoped; RLS policies are in migration 0004. Only the SHA-256 of the token is
    stored. Single use: `accepted_at` is set by a conditional UPDATE.
    """

    __tablename__ = "invitations"
    __table_args__ = (
        CheckConstraint("role in ('owner', 'admin', 'member')", name="role"),
        CheckConstraint("email = lower(btrim(email))", name="email_normalized"),
        CheckConstraint("email_mismatches >= 0", name="email_mismatches_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Wrong e-mails typed with this link on the new-account path; at the limit the
    # invitation is revoked (ADR-0004, migration 0007).
    email_mismatches: Mapped[int] = mapped_column(Integer, server_default="0")
