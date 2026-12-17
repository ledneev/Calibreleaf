"""Append-only nominal USD history. Historical IDs survive project deletion."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from benchpress_api.db import Base

USD = Numeric(24, 12)


class BudgetPool(Base):
    __tablename__ = "budget_pools"
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BudgetEntry(Base):
    __tablename__ = "budget_ledger"
    __table_args__ = (
        UniqueConstraint("org_id", "original_id", "experiment_id", "cell_id"),
        ForeignKeyConstraint(
            ["org_id", "reservation_id", "experiment_id", "cell_id"],
            [
                "budget_ledger.org_id",
                "budget_ledger.original_id",
                "budget_ledger.experiment_id",
                "budget_ledger.cell_id",
            ],
            name="fk_budget_child_original",
        ),
        Index(
            "uq_budget_original",
            "org_id",
            "experiment_id",
            "cell_id",
            unique=True,
            postgresql_where=text("subtype='original'"),
        ),
        Index(
            "uq_budget_overrun",
            "org_id",
            "reservation_id",
            unique=True,
            postgresql_where=text("subtype='overrun'"),
        ),
        Index(
            "uq_budget_release",
            "org_id",
            "reservation_id",
            unique=True,
            postgresql_where=text("kind='release'"),
        ),
        Index(
            "uq_budget_actual",
            "org_id",
            "reservation_id",
            "result_id",
            unique=True,
            postgresql_where=text("kind='actual'"),
        ),
        UniqueConstraint("org_id", "pool_operation_id", name="uq_budget_operation"),
        UniqueConstraint("org_id", "pool_revision", name="uq_budget_revision"),
        Index("ix_budget_reservation", "org_id", "reservation_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("budget_pools.org_id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str]
    subtype: Mapped[str | None]
    amount_usd: Mapped[Decimal] = mapped_column(USD)
    actor_user_id: Mapped[uuid.UUID | None]
    pool_operation_id: Mapped[uuid.UUID | None]
    pool_revision: Mapped[int | None]
    reservation_id: Mapped[uuid.UUID | None]
    experiment_id: Mapped[uuid.UUID | None]
    cell_id: Mapped[uuid.UUID | None]
    original_id: Mapped[uuid.UUID | None] = mapped_column(
        Computed("CASE WHEN kind='reserve' AND subtype='original' THEN id END", persisted=True)
    )
    snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    result_id: Mapped[uuid.UUID | None]
    generation: Mapped[int | None]
    result_status: Mapped[str | None]
    basis: Mapped[str | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cached_input_tokens: Mapped[int | None]
    reasoning_tokens: Mapped[int | None]
