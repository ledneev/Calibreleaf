from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column

from benchpress_api.db import Base


class LoginAttempt(Base):
    """Aggregated failed-login counter per key and window (ADR-0004, "Защита входа").

    One row per (kind, key, window), upserted on each failure. `key_hash` is an HMAC of
    the normalized e-mail or IP key, so neither is stored. Not tenant-scoped.
    """

    __tablename__ = "login_attempts"
    __table_args__ = (CheckConstraint("kind in ('account', 'ip')", name="kind"),)

    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    key_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    # Indexed for the cleanup of windows older than the longest one.
    window_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, index=True
    )
    failures: Mapped[int] = mapped_column(Integer)
    last_failure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
