import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from benchpress_api.db import Base


class Dataset(Base):
    """An immutable set of items uploaded into a project (decision R9; ADR-0005).

    Tenant-scoped; RLS policies are in migration 0006. The composite foreign key keeps
    a dataset in the same organization as its project.
    """

    __tablename__ = "datasets"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        ForeignKeyConstraint(
            ["org_id", "project_id"],
            ["projects.org_id", "projects.id"],
            ondelete="CASCADE",
        ),
        # Unique per project, ignoring case (stage plan, projects decision 6).
        Index(
            "uq_datasets_org_id_project_id_name",
            "org_id",
            "project_id",
            text("lower(name)"),
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    org_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    name: Mapped[str] = mapped_column(Text)
    row_count: Mapped[int] = mapped_column(Integer)
    # Union of the keys of all items, in first-seen order.
    columns: Mapped[list[str]] = mapped_column(ARRAY(Text))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DatasetItem(Base):
    """One item of a dataset: a flat JSON object (one Postgres row per item, decision R9)."""

    __tablename__ = "dataset_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "dataset_id"],
            ["datasets.org_id", "datasets.id"],
            ondelete="CASCADE",
        ),
    )

    org_id: Mapped[uuid.UUID]
    dataset_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    idx: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
