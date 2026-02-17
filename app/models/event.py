"""Event model."""

from datetime import datetime
from typing import Optional, TYPE_CHECKING

from sqlalchemy import String, Text, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.calendar import Calendar


class Event(Base):
    """Calendar event model."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)

    # Source reference
    uid: Mapped[str] = mapped_column(String(255), index=True)
    calendar_id: Mapped[int] = mapped_column(ForeignKey("calendars.id"))

    # Event details
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Time
    start_time: Mapped[datetime] = mapped_column(DateTime)
    end_time: Mapped[datetime] = mapped_column(DateTime)
    all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    timezone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    # Recurrence
    recurrence_rule: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    recurrence_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Raw data for sync
    raw_ical: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    checksum: Mapped[str] = mapped_column(String(64))  # SHA-256 hash

    # Sync metadata
    last_modified: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationships
    calendar: Mapped["Calendar"] = relationship("Calendar", back_populates="events")

    def __repr__(self) -> str:
        return f"<Event(id={self.id}, title='{self.title}', start={self.start_time})>"
