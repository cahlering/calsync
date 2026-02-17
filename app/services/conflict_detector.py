"""Conflict detection service for identifying calendar conflicts."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.models.calendar import Calendar
from app.models.event import Event
from app.models.conflict import Conflict, ConflictType, ConflictStatus


@dataclass
class ConflictInfo:
    """Information about a detected conflict."""
    event_a_id: int
    event_b_id: int
    conflict_type: ConflictType
    differences: dict = None

    def to_dict(self) -> dict:
        return {
            "event_a_id": self.event_a_id,
            "event_b_id": self.event_b_id,
            "conflict_type": self.conflict_type.value,
            "differences": self.differences,
        }


def events_overlap(event_a: Event, event_b: Event) -> bool:
    """
    Check if two events overlap in time.

    Args:
        event_a: First event
        event_b: Second event

    Returns:
        True if events overlap
    """
    # Make sure we're comparing datetime objects
    a_start = event_a.start_time
    a_end = event_a.end_time
    b_start = event_b.start_time
    b_end = event_b.end_time

    # Events overlap if one starts before the other ends
    return a_start < b_end and b_start < a_end


def normalize_title(title: str) -> str:
    """Normalize a title for comparison."""
    return title.lower().strip()


def events_are_duplicates(event_a: Event, event_b: Event) -> bool:
    """
    Check if two events are likely duplicates.

    Duplicates are events with the same title and overlapping times,
    but from different calendars.

    Args:
        event_a: First event
        event_b: Second event

    Returns:
        True if events appear to be duplicates
    """
    # Must be from different calendars
    if event_a.calendar_id == event_b.calendar_id:
        return False

    # Same UID means definitely the same event
    if event_a.uid == event_b.uid:
        return True

    # Check if titles match (normalized)
    if normalize_title(event_a.title) != normalize_title(event_b.title):
        return False

    # Check if times are very close (within 5 minutes)
    time_diff = abs((event_a.start_time - event_b.start_time).total_seconds())
    if time_diff > 300:  # 5 minutes
        return False

    return True


def get_field_differences(event_a: Event, event_b: Event) -> dict:
    """
    Get the differences between two events.

    Args:
        event_a: First event
        event_b: Second event

    Returns:
        Dictionary of field differences
    """
    differences = {}

    fields_to_compare = [
        ("title", event_a.title, event_b.title),
        ("description", event_a.description, event_b.description),
        ("location", event_a.location, event_b.location),
        ("start_time", str(event_a.start_time), str(event_b.start_time)),
        ("end_time", str(event_a.end_time), str(event_b.end_time)),
        ("all_day", event_a.all_day, event_b.all_day),
    ]

    for field_name, val_a, val_b in fields_to_compare:
        if val_a != val_b:
            differences[field_name] = {
                "event_a": val_a,
                "event_b": val_b,
            }

    return differences


def detect_duplicates(db: Session) -> list[ConflictInfo]:
    """
    Detect duplicate events across calendars.

    Args:
        db: Database session

    Returns:
        List of ConflictInfo for detected duplicates
    """
    conflicts = []

    # Get all events grouped by normalized title
    events = db.query(Event).order_by(Event.start_time).all()

    # Group events by normalized title
    by_title: dict[str, list[Event]] = {}
    for event in events:
        key = normalize_title(event.title)
        if key not in by_title:
            by_title[key] = []
        by_title[key].append(event)

    # Check for duplicates within each title group
    for title, title_events in by_title.items():
        if len(title_events) < 2:
            continue

        # Compare all pairs
        for i, event_a in enumerate(title_events):
            for event_b in title_events[i + 1:]:
                if events_are_duplicates(event_a, event_b):
                    differences = get_field_differences(event_a, event_b)
                    conflicts.append(ConflictInfo(
                        event_a_id=event_a.id,
                        event_b_id=event_b.id,
                        conflict_type=ConflictType.DUPLICATE,
                        differences=differences,
                    ))

    return conflicts


def detect_time_overlaps(
    db: Session,
    same_calendar_only: bool = False,
    min_overlap_minutes: int = 0,
) -> list[ConflictInfo]:
    """
    Detect events that overlap in time.

    Args:
        db: Database session
        same_calendar_only: Only detect overlaps within same calendar
        min_overlap_minutes: Minimum overlap duration to report

    Returns:
        List of ConflictInfo for detected overlaps
    """
    conflicts = []

    # Get all non-all-day events, sorted by start time
    events = db.query(Event).filter(
        Event.all_day == False
    ).order_by(Event.start_time).all()

    # Use a sliding window approach
    for i, event_a in enumerate(events):
        # Only check events that could possibly overlap
        # (start within duration of this event)
        max_end = event_a.end_time

        for event_b in events[i + 1:]:
            # If event_b starts after event_a ends, no more overlaps possible
            if event_b.start_time >= max_end:
                break

            # Skip if same calendar and we only want cross-calendar
            if same_calendar_only and event_a.calendar_id != event_b.calendar_id:
                continue
            if not same_calendar_only and event_a.calendar_id == event_b.calendar_id:
                continue

            # Skip if these are duplicates (handled separately)
            if events_are_duplicates(event_a, event_b):
                continue

            if events_overlap(event_a, event_b):
                # Calculate overlap duration
                overlap_start = max(event_a.start_time, event_b.start_time)
                overlap_end = min(event_a.end_time, event_b.end_time)
                overlap_minutes = (overlap_end - overlap_start).total_seconds() / 60

                if overlap_minutes >= min_overlap_minutes:
                    conflicts.append(ConflictInfo(
                        event_a_id=event_a.id,
                        event_b_id=event_b.id,
                        conflict_type=ConflictType.TIME_OVERLAP,
                        differences={
                            "overlap_minutes": round(overlap_minutes, 1),
                            "overlap_start": overlap_start.isoformat(),
                            "overlap_end": overlap_end.isoformat(),
                        },
                    ))

    return conflicts


def detect_field_mismatches(db: Session) -> list[ConflictInfo]:
    """
    Detect events with the same UID but different field values.

    This happens when the same event is synced from multiple sources
    but has been modified differently.

    Args:
        db: Database session

    Returns:
        List of ConflictInfo for detected mismatches
    """
    conflicts = []

    # Get events grouped by UID
    events = db.query(Event).order_by(Event.uid).all()

    by_uid: dict[str, list[Event]] = {}
    for event in events:
        if event.uid not in by_uid:
            by_uid[event.uid] = []
        by_uid[event.uid].append(event)

    # Check for mismatches within each UID group
    for uid, uid_events in by_uid.items():
        if len(uid_events) < 2:
            continue

        # Compare all pairs from different calendars
        for i, event_a in enumerate(uid_events):
            for event_b in uid_events[i + 1:]:
                if event_a.calendar_id == event_b.calendar_id:
                    continue

                # Check if checksums differ (meaning content differs)
                if event_a.checksum != event_b.checksum:
                    differences = get_field_differences(event_a, event_b)
                    if differences:  # Only if there are actual differences
                        conflicts.append(ConflictInfo(
                            event_a_id=event_a.id,
                            event_b_id=event_b.id,
                            conflict_type=ConflictType.FIELD_MISMATCH,
                            differences=differences,
                        ))

    return conflicts


def detect_all_conflicts(
    db: Session,
    detect_overlaps: bool = True,
    detect_duplicates_flag: bool = True,
    detect_mismatches: bool = True,
) -> list[ConflictInfo]:
    """
    Run all conflict detection algorithms.

    Args:
        db: Database session
        detect_overlaps: Whether to detect time overlaps
        detect_duplicates_flag: Whether to detect duplicates
        detect_mismatches: Whether to detect field mismatches

    Returns:
        Combined list of all detected conflicts
    """
    conflicts = []

    if detect_duplicates_flag:
        conflicts.extend(detect_duplicates(db))

    if detect_overlaps:
        conflicts.extend(detect_time_overlaps(db, same_calendar_only=False))

    if detect_mismatches:
        conflicts.extend(detect_field_mismatches(db))

    return conflicts


def save_conflicts(db: Session, conflicts: list[ConflictInfo]) -> int:
    """
    Save detected conflicts to the database.

    Avoids creating duplicate conflict records.

    Args:
        db: Database session
        conflicts: List of detected conflicts

    Returns:
        Number of new conflicts created
    """
    created = 0

    for conflict_info in conflicts:
        # Check if this conflict already exists
        existing = db.query(Conflict).filter(
            or_(
                and_(
                    Conflict.event_a_id == conflict_info.event_a_id,
                    Conflict.event_b_id == conflict_info.event_b_id,
                ),
                and_(
                    Conflict.event_a_id == conflict_info.event_b_id,
                    Conflict.event_b_id == conflict_info.event_a_id,
                ),
            ),
            Conflict.conflict_type == conflict_info.conflict_type,
        ).first()

        if existing:
            # Update differences if changed
            if conflict_info.differences:
                existing.differences = json.dumps(conflict_info.differences)
            continue

        # Create new conflict
        conflict = Conflict(
            event_a_id=conflict_info.event_a_id,
            event_b_id=conflict_info.event_b_id,
            conflict_type=conflict_info.conflict_type,
            status=ConflictStatus.PENDING,
            differences=json.dumps(conflict_info.differences) if conflict_info.differences else None,
        )
        db.add(conflict)
        created += 1

    db.commit()
    return created


def run_conflict_detection(db: Session) -> dict:
    """
    Run full conflict detection and save results.

    Args:
        db: Database session

    Returns:
        Summary of detection results
    """
    # Detect all conflicts
    conflicts = detect_all_conflicts(db)

    # Save to database
    new_conflicts = save_conflicts(db, conflicts)

    # Get counts by type
    type_counts = {}
    for conflict in conflicts:
        conflict_type = conflict.conflict_type.value
        type_counts[conflict_type] = type_counts.get(conflict_type, 0) + 1

    # Get total pending conflicts
    pending_count = db.query(Conflict).filter(
        Conflict.status == ConflictStatus.PENDING
    ).count()

    return {
        "detected": len(conflicts),
        "new_conflicts": new_conflicts,
        "by_type": type_counts,
        "total_pending": pending_count,
    }


def resolve_conflict(
    db: Session,
    conflict_id: int,
    resolution: ConflictStatus,
    notes: Optional[str] = None,
) -> bool:
    """
    Resolve a conflict.

    Args:
        db: Database session
        conflict_id: ID of conflict to resolve
        resolution: Resolution status
        notes: Optional resolution notes

    Returns:
        True if conflict was resolved
    """
    conflict = db.query(Conflict).filter(Conflict.id == conflict_id).first()
    if not conflict:
        return False

    conflict.status = resolution
    conflict.resolution_notes = notes
    conflict.resolved_at = datetime.now(timezone.utc)

    # If resolution involves deleting an event, do it
    if resolution == ConflictStatus.RESOLVED_A:
        # Keep event A, optionally delete event B for duplicates
        if conflict.conflict_type == ConflictType.DUPLICATE:
            db.query(Event).filter(Event.id == conflict.event_b_id).delete()

    elif resolution == ConflictStatus.RESOLVED_B:
        # Keep event B, optionally delete event A for duplicates
        if conflict.conflict_type == ConflictType.DUPLICATE:
            db.query(Event).filter(Event.id == conflict.event_a_id).delete()

    db.commit()
    return True


def get_conflict_summary(db: Session) -> dict:
    """
    Get a summary of all conflicts.

    Args:
        db: Database session

    Returns:
        Summary dictionary
    """
    all_conflicts = db.query(Conflict).all()

    pending = [c for c in all_conflicts if c.status == ConflictStatus.PENDING]
    resolved = [c for c in all_conflicts if c.status != ConflictStatus.PENDING]

    pending_by_type = {}
    for c in pending:
        t = c.conflict_type.value
        pending_by_type[t] = pending_by_type.get(t, 0) + 1

    return {
        "total": len(all_conflicts),
        "pending": len(pending),
        "resolved": len(resolved),
        "pending_by_type": pending_by_type,
    }
