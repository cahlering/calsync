"""ICS export service for generating calendar files."""

from datetime import datetime, timezone
from typing import Optional

from icalendar import Calendar as ICalendar, Event as ICalEvent, vText
from sqlalchemy.orm import Session

from app.models.calendar import Calendar
from app.models.event import Event


def create_ical_event(event: Event) -> ICalEvent:
    """
    Convert an Event model to an iCalendar VEVENT.

    Args:
        event: Event model instance

    Returns:
        iCalendar Event object
    """
    ical_event = ICalEvent()

    # Required properties
    ical_event.add("uid", event.uid)
    ical_event.add("dtstamp", datetime.now(timezone.utc))

    # Time properties
    if event.all_day:
        ical_event.add("dtstart", event.start_time.date())
        ical_event.add("dtend", event.end_time.date())
    else:
        ical_event.add("dtstart", event.start_time)
        ical_event.add("dtend", event.end_time)

    # Summary (title)
    ical_event.add("summary", event.title)

    # Optional properties
    if event.description:
        ical_event.add("description", event.description)

    if event.location:
        ical_event.add("location", event.location)

    if event.recurrence_rule:
        # Parse and add RRULE
        ical_event.add("rrule", event.recurrence_rule)

    if event.last_modified:
        ical_event.add("last-modified", event.last_modified)

    return ical_event


def export_calendar(
    db: Session,
    calendar_id: int,
    calendar_name: Optional[str] = None,
) -> bytes:
    """
    Export a single calendar to ICS format.

    Args:
        db: Database session
        calendar_id: ID of calendar to export
        calendar_name: Optional name override for the calendar

    Returns:
        ICS file content as bytes
    """
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        raise ValueError(f"Calendar not found: {calendar_id}")

    events = db.query(Event).filter(Event.calendar_id == calendar_id).all()

    return _create_ics_content(
        events=events,
        calendar_name=calendar_name or calendar.name,
    )


def export_all_calendars(
    db: Session,
    calendar_name: str = "CalSync Export",
    enabled_only: bool = True,
) -> bytes:
    """
    Export all calendars merged into a single ICS file.

    Args:
        db: Database session
        calendar_name: Name for the exported calendar
        enabled_only: Only include events from enabled calendars

    Returns:
        ICS file content as bytes
    """
    query = db.query(Event)

    if enabled_only:
        # Join with Calendar to filter by enabled
        query = query.join(Calendar).filter(Calendar.enabled == True)

    events = query.all()

    return _create_ics_content(
        events=events,
        calendar_name=calendar_name,
    )


def export_events_by_filter(
    db: Session,
    calendar_name: str = "CalSync Export",
    calendar_ids: Optional[list[int]] = None,
    start_after: Optional[datetime] = None,
    start_before: Optional[datetime] = None,
    search: Optional[str] = None,
) -> bytes:
    """
    Export events matching filter criteria.

    Args:
        db: Database session
        calendar_name: Name for the exported calendar
        calendar_ids: Filter by specific calendar IDs
        start_after: Only events starting after this time
        start_before: Only events starting before this time
        search: Search term for title/description

    Returns:
        ICS file content as bytes
    """
    query = db.query(Event)

    if calendar_ids:
        query = query.filter(Event.calendar_id.in_(calendar_ids))

    if start_after:
        query = query.filter(Event.start_time >= start_after)

    if start_before:
        query = query.filter(Event.start_time <= start_before)

    if search:
        pattern = f"%{search}%"
        query = query.filter(
            Event.title.ilike(pattern) | Event.description.ilike(pattern)
        )

    events = query.order_by(Event.start_time).all()

    return _create_ics_content(
        events=events,
        calendar_name=calendar_name,
    )


def _create_ics_content(
    events: list[Event],
    calendar_name: str,
) -> bytes:
    """
    Create ICS content from a list of events.

    Args:
        events: List of Event models
        calendar_name: Name for the calendar

    Returns:
        ICS file content as bytes
    """
    cal = ICalendar()

    # Calendar metadata
    cal.add("prodid", "-//CalSync//Calendar Export//EN")
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    cal.add("method", "PUBLISH")
    cal.add("x-wr-calname", calendar_name)

    # Add events
    for event in events:
        ical_event = create_ical_event(event)
        cal.add_component(ical_event)

    return cal.to_ical()
