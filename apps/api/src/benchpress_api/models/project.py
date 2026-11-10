import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from benchpress_api.db import Base


class Project(Base):
    """A group of datasets (and later runs) inside an organization.

    Tenant-scoped; RLS policies are in migration 0005. `UNIQUE (org_id, id)` is the target
    of the composite foreign keys of child tables (ADR-0004: every tenant-scoped table
    keeps its own org_id).
    """

    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        # Names are unique per organization, ignoring case (stage plan, projects decision 6).
        Index("uq_projects_org_id_name", "org_id", text("lower(name)"), unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    # Who may edit or delete it as a member (decision R13). Users are never deleted in
    # stage 1; SET NULL keeps the project if that changes.
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
