"""Conflict tracking model."""

import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, DateTime, ForeignKey, Enum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class ConflictType(str, enum.Enum):
    """Types of conflicts that can occur between events."""
    DUPLICATE = "duplicate"       # Same event from different sources
    TIME_OVERLAP = "time_overlap" # Events that overlap in time
    FIELD_MISMATCH = "field_mismatch"  # Same event with different field values


class ConflictStatus(str, enum.Enum):
    """Resolution status for conflicts."""
    PENDING = "pending"
    RESOLVED_A = "resolved_a"  # Kept event A
    RESOLVED_B = "resolved_b"  # Kept event B
    MERGED = "merged"          # Merged both events
    IGNORED = "ignored"        # User chose to ignore conflict


class Conflict(Base):
    """Conflict model for tracking and resolving event conflicts."""

    __tablename__ = "conflicts"

    id: Mapped[int] = mapped_column(primary_key=True)

    # Conflicting events
    event_a_id: Mapped[int] = mapped_column(ForeignKey("events.id"))
    event_b_id: Mapped[int] = mapped_column(ForeignKey("events.id"))

    # Conflict details
    conflict_type: Mapped[ConflictType] = mapped_column(Enum(ConflictType))
    status: Mapped[ConflictStatus] = mapped_column(
        Enum(ConflictStatus), default=ConflictStatus.PENDING
    )

    # Field-level differences (JSON string)
    differences: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Resolution notes
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    # Relationships
    event_a: Mapped["Event"] = relationship("Event", foreign_keys=[event_a_id])
    event_b: Mapped["Event"] = relationship("Event", foreign_keys=[event_b_id])

    def __repr__(self) -> str:
        return f"<Conflict(id={self.id}, type={self.conflict_type.value}, status={self.status.value})>"
