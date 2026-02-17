"""ICS file parsing service."""

import hashlib
from datetime import datetime, date
from pathlib import Path
from typing import BinaryIO

from icalendar import Calendar as ICalendar
from dateutil import tz

from app.models.event import Event


def compute_checksum(data: str) -> str:
    """Compute SHA-256 checksum for change detection."""
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def parse_datetime(dt_value) -> tuple[datetime, bool]:
    """
    Parse iCalendar datetime value.

    Returns tuple of (datetime, is_all_day).
    """
    if dt_value is None:
        return None, False

    dt = dt_value.dt

    # All-day events have date objects, not datetime
    if isinstance(dt, date) and not isinstance(dt, datetime):
        # Convert date to datetime at midnight
        return datetime.combine(dt, datetime.min.time()), True

    # Ensure datetime is timezone-aware or convert to UTC
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            # Naive datetime - assume UTC
            dt = dt.replace(tzinfo=tz.UTC)
        return dt, False

    return None, False


def get_timezone(component) -> str | None:
    """Extract timezone from DTSTART if available."""
    dtstart = component.get("dtstart")
    if dtstart and hasattr(dtstart, "params"):
        tzid = dtstart.params.get("TZID")
        if tzid:
            return str(tzid)
    return None


def parse_ics_content(content: bytes, calendar_id: int) -> list[dict]:
    """
    Parse ICS content and return list of event dictionaries.

    Args:
        content: Raw ICS file content as bytes
        calendar_id: ID of the calendar to associate events with

    Returns:
        List of dictionaries containing event data ready for Event model
    """
    cal = ICalendar.from_ical(content)
    events = []

    for component in cal.walk():
        if component.name != "VEVENT":
            continue

        # Extract UID (required for sync)
        uid = str(component.get("uid", ""))
        if not uid:
            # Generate a UID if missing
            uid = f"generated-{hashlib.md5(component.to_ical()).hexdigest()}"

        # Extract basic properties
        title = str(component.get("summary", "Untitled Event"))
        description = component.get("description")
        if description:
            description = str(description)

        location = component.get("location")
        if location:
            location = str(location)

        # Parse times
        start_time, all_day = parse_datetime(component.get("dtstart"))
        end_time, _ = parse_datetime(component.get("dtend"))

        if start_time is None:
            # Skip events without a start time
            continue

        # If no end time, default to start time (instantaneous event)
        if end_time is None:
            end_time = start_time

        # Extract recurrence rule
        rrule = component.get("rrule")
        recurrence_rule = None
        if rrule:
            recurrence_rule = rrule.to_ical().decode("utf-8")

        # Recurrence ID for exceptions
        recurrence_id = component.get("recurrence-id")
        if recurrence_id:
            recurrence_id = str(recurrence_id.dt)

        # Last modified time
        last_modified = component.get("last-modified")
        if last_modified:
            last_modified, _ = parse_datetime(last_modified)
        if last_modified is None:
            last_modified = datetime.utcnow()

        # Get timezone
        timezone = get_timezone(component)

        # Store raw iCal for potential re-export
        raw_ical = component.to_ical().decode("utf-8")

        # Compute checksum for change detection
        checksum_data = f"{title}|{description}|{location}|{start_time}|{end_time}|{recurrence_rule}"
        checksum = compute_checksum(checksum_data)

        events.append({
            "uid": uid,
            "calendar_id": calendar_id,
            "title": title,
            "description": description,
            "location": location,
            "start_time": start_time,
            "end_time": end_time,
            "all_day": all_day,
            "timezone": timezone,
            "recurrence_rule": recurrence_rule,
            "recurrence_id": recurrence_id,
            "raw_ical": raw_ical,
            "checksum": checksum,
            "last_modified": last_modified,
        })

    return events


def parse_ics_file(file_path: Path, calendar_id: int) -> list[dict]:
    """
    Parse an ICS file from disk.

    Args:
        file_path: Path to the ICS file
        calendar_id: ID of the calendar to associate events with

    Returns:
        List of event dictionaries
    """
    with open(file_path, "rb") as f:
        content = f.read()
    return parse_ics_content(content, calendar_id)


def parse_ics_upload(file: BinaryIO, calendar_id: int) -> list[dict]:
    """
    Parse an uploaded ICS file.

    Args:
        file: File-like object with ICS content
        calendar_id: ID of the calendar to associate events with

    Returns:
        List of event dictionaries
    """
    content = file.read()
    return parse_ics_content(content, calendar_id)
