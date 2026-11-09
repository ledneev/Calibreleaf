import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from benchpress_api.db import Base


class Membership(Base):
    """A user's role in an organization. Tenant-scoped, RLS policies are in migration 0002."""

    __tablename__ = "memberships"
    __table_args__ = (CheckConstraint("role in ('owner', 'admin', 'member')", name="role"),)

    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    # Indexed: the "my organizations" policy on organizations looks memberships up by user.
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
