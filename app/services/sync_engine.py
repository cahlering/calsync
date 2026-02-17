"""Sync engine for coordinating calendar synchronization."""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.models.calendar import Calendar, SourceType
from app.models.event import Event
from app.services.ics_parser import parse_ics_content


@dataclass
class SyncResult:
    """Result of a sync operation."""
    calendar_id: int
    calendar_name: str
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    errors: list[str] = None

    def __post_init__(self):
        if self.errors is None:
            self.errors = []

    @property
    def total_changes(self) -> int:
        return self.added + self.updated + self.removed

    def to_dict(self) -> dict:
        return {
            "calendar_id": self.calendar_id,
            "calendar_name": self.calendar_name,
            "added": self.added,
            "updated": self.updated,
            "removed": self.removed,
            "unchanged": self.unchanged,
            "total_changes": self.total_changes,
            "errors": self.errors,
        }


def fetch_events_from_source(calendar: Calendar) -> tuple[list[dict], list[str]]:
    """
    Fetch events from a calendar's source.

    Args:
        calendar: Calendar model instance

    Returns:
        Tuple of (events_data, errors)
    """
    events_data = []
    errors = []

    if calendar.source_type == SourceType.ICS_FILE:
        if not calendar.file_path:
            errors.append("ICS file path not set")
            return events_data, errors

        file_path = Path(calendar.file_path)
        if not file_path.exists():
            errors.append(f"ICS file not found: {calendar.file_path}")
            return events_data, errors

        try:
            with open(file_path, "rb") as f:
                content = f.read()
            events_data = parse_ics_content(content, calendar.id)
        except Exception as e:
            errors.append(f"Failed to parse ICS file: {str(e)}")

    elif calendar.source_type == SourceType.GOOGLE:
        if not calendar.credentials or not calendar.external_id:
            errors.append("Google Calendar not properly configured")
            return events_data, errors

        try:
            from app.services import google_cal

            credentials_data = json.loads(calendar.credentials)
            credentials_data, _ = google_cal.refresh_credentials_if_needed(credentials_data)

            events_data = google_cal.fetch_google_events(
                credentials_data,
                calendar.external_id,
                calendar.id,
            )
        except Exception as e:
            errors.append(f"Failed to fetch from Google Calendar: {str(e)}")

    elif calendar.source_type == SourceType.OUTLOOK:
        errors.append("Outlook sync not yet implemented")

    elif calendar.source_type == SourceType.APPLE:
        errors.append("Apple Calendar sync not yet implemented")

    else:
        errors.append(f"Unknown source type: {calendar.source_type}")

    return events_data, errors


def sync_calendar(db: Session, calendar: Calendar) -> SyncResult:
    """
    Synchronize a single calendar with its source.

    Args:
        db: Database session
        calendar: Calendar to sync

    Returns:
        SyncResult with sync statistics
    """
    result = SyncResult(
        calendar_id=calendar.id,
        calendar_name=calendar.name,
    )

    # Fetch events from source
    events_data, errors = fetch_events_from_source(calendar)
    result.errors.extend(errors)

    if errors and not events_data:
        return result

    # Get existing events
    existing_events = {
        e.uid: e for e in db.query(Event).filter(
            Event.calendar_id == calendar.id
        ).all()
    }

    # Process fetched events
    seen_uids = set()
    for event_data in events_data:
        uid = event_data["uid"]
        seen_uids.add(uid)

        if uid in existing_events:
            existing = existing_events[uid]
            if existing.checksum != event_data["checksum"]:
                # Update changed event
                for key, value in event_data.items():
                    setattr(existing, key, value)
                existing.updated_at = datetime.now(timezone.utc)
                result.updated += 1
            else:
                result.unchanged += 1
        else:
            # Add new event
            event = Event(**event_data)
            db.add(event)
            result.added += 1

    # Remove events no longer in source
    for uid, event in existing_events.items():
        if uid not in seen_uids:
            db.delete(event)
            result.removed += 1

    # Update calendar sync timestamp
    calendar.last_synced = datetime.now(timezone.utc)

    db.commit()
    return result


def sync_all_calendars(db: Session, enabled_only: bool = True) -> list[SyncResult]:
    """
    Synchronize all calendars.

    Args:
        db: Database session
        enabled_only: Only sync enabled calendars

    Returns:
        List of SyncResult for each calendar
    """
    query = db.query(Calendar)
    if enabled_only:
        query = query.filter(Calendar.enabled == True)

    calendars = query.all()
    results = []

    for calendar in calendars:
        try:
            result = sync_calendar(db, calendar)
            results.append(result)
        except Exception as e:
            results.append(SyncResult(
                calendar_id=calendar.id,
                calendar_name=calendar.name,
                errors=[f"Unexpected error: {str(e)}"],
            ))

    return results


def get_sync_status(db: Session) -> dict:
    """
    Get overall sync status for all calendars.

    Returns:
        Dictionary with sync status information
    """
    calendars = db.query(Calendar).all()

    total_events = db.query(Event).count()
    enabled_calendars = sum(1 for c in calendars if c.enabled)

    # Find oldest and newest sync times
    sync_times = [c.last_synced for c in calendars if c.last_synced]
    oldest_sync = min(sync_times) if sync_times else None
    newest_sync = max(sync_times) if sync_times else None

    # Calendars that haven't been synced
    never_synced = [c.name for c in calendars if not c.last_synced]

    return {
        "total_calendars": len(calendars),
        "enabled_calendars": enabled_calendars,
        "total_events": total_events,
        "oldest_sync": oldest_sync.isoformat() if oldest_sync else None,
        "newest_sync": newest_sync.isoformat() if newest_sync else None,
        "never_synced": never_synced,
        "calendars": [
            {
                "id": c.id,
                "name": c.name,
                "source_type": c.source_type.value,
                "enabled": c.enabled,
                "last_synced": c.last_synced.isoformat() if c.last_synced else None,
                "event_count": db.query(Event).filter(Event.calendar_id == c.id).count(),
            }
            for c in calendars
        ],
    }
