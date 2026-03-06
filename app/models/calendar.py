"""Calendar source model."""

import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, Boolean, DateTime, Enum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class SourceType(str, enum.Enum):
    """Calendar source types."""
    ICS_FILE = "ics_file"
    ICS_URL = "ics_url"
    GOOGLE = "google"
    OUTLOOK = "outlook"
    APPLE = "apple"


class Calendar(Base):
    """Calendar source model representing a connected calendar."""

    __tablename__ = "calendars"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    source_type: Mapped[SourceType] = mapped_column(Enum(SourceType))

    # For OAuth-based sources
    credentials: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    external_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # For ICS file sources
    file_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Sync state
    last_synced: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    # Metadata
    color: Mapped[Optional[str]] = mapped_column(String(7), nullable=True)  # Hex color
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationships
    events: Mapped[list["Event"]] = relationship(
        "Event", back_populates="calendar", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Calendar(id={self.id}, name='{self.name}', type={self.source_type.value})>"
