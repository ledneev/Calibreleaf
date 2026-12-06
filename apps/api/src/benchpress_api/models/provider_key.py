import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from benchpress_api.db import Base

Provider = Literal["groq"]
KeyStatus = Literal["valid", "unverified", "invalid"]
KeyErrorCode = Literal[
    "rate_limited",
    "provider_unavailable",
    "provider_timeout",
    "provider_network_error",
    "provider_key_rejected",
]
KeyEvent = Literal["created", "replaced", "deleted", "verified", "rejected", "marked_invalid"]


class ProviderKey(Base):
    __tablename__ = "provider_keys"
    __table_args__ = (
        UniqueConstraint("org_id", "provider", name="uq_provider_keys_org_id_provider"),
        CheckConstraint("provider = 'groq' AND label = 'Groq'", name="provider_label"),
        CheckConstraint("length(last4) = 4", name="last4"),
        CheckConstraint("revision > 0", name="revision"),
        CheckConstraint("status IN ('valid', 'unverified', 'invalid')", name="status"),
        CheckConstraint("octet_length(ciphertext) BETWEEN 21 AND 528", name="ciphertext"),
        CheckConstraint(
            "octet_length(nonce) = 12 AND octet_length(dek_nonce) = 12"
            " AND octet_length(wrapped_dek) = 48 AND kek_version > 0",
            name="envelope",
        ),
        CheckConstraint(
            "last_error_code IN ('rate_limited', 'provider_unavailable', 'provider_timeout',"
            " 'provider_network_error', 'provider_key_rejected')",
            name="last_error_code",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    provider: Mapped[Provider] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text)
    last4: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(server_default="1")
    status: Mapped[KeyStatus] = mapped_column(Text)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    wrapped_dek: Mapped[bytes] = mapped_column(LargeBinary)
    dek_nonce: Mapped[bytes] = mapped_column(LargeBinary)
    kek_version: Mapped[int]
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[KeyErrorCode | None] = mapped_column(Text)


class ProviderKeyEvent(Base):
    __tablename__ = "provider_key_events"
    __table_args__ = (
        CheckConstraint("provider = 'groq'", name="provider"),
        CheckConstraint(
            "event IN ('created', 'replaced', 'deleted', 'verified', 'rejected', 'marked_invalid')",
            name="event",
        ),
        CheckConstraint(
            "(event = 'rejected' AND kek_version IS NULL)"
            " OR (event <> 'rejected' AND kek_version IS NOT NULL AND kek_version > 0)",
            name="kek_version",
        ),
        Index("ix_provider_key_events_org_id_at", "org_id", "at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    # History must survive key deletion, and rejected creates have no active key.
    key_id: Mapped[uuid.UUID]
    provider: Mapped[Provider] = mapped_column(Text)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    event: Mapped[KeyEvent] = mapped_column(Text)
    kek_version: Mapped[int | None]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
