"""Event management endpoints."""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.event import Event
from app.models.calendar import Calendar
from app.schemas import EventResponse, EventListResponse

router = APIRouter(prefix="/events", tags=["events"])


@router.get("", response_model=EventListResponse)
def list_events(
    calendar_id: Optional[int] = Query(None, description="Filter by calendar ID"),
    start_after: Optional[datetime] = Query(None, description="Events starting after this time"),
    start_before: Optional[datetime] = Query(None, description="Events starting before this time"),
    search: Optional[str] = Query(None, description="Search in title and description"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """
    List events with optional filtering.

    - **calendar_id**: Filter to events from a specific calendar
    - **start_after**: Only events starting after this datetime
    - **start_before**: Only events starting before this datetime
    - **search**: Search term to filter by title/description
    - **limit**: Maximum number of events to return (default 100)
    - **offset**: Number of events to skip for pagination
    """
    query = db.query(Event)

    # Apply filters
    if calendar_id is not None:
        query = query.filter(Event.calendar_id == calendar_id)

    if start_after is not None:
        query = query.filter(Event.start_time >= start_after)

    if start_before is not None:
        query = query.filter(Event.start_time <= start_before)

    if search:
        search_pattern = f"%{search}%"
        query = query.filter(
            Event.title.ilike(search_pattern) | Event.description.ilike(search_pattern)
        )

    # Get total count before pagination
    total = query.count()

    # Apply ordering and pagination
    events = query.order_by(Event.start_time).offset(offset).limit(limit).all()

    return EventListResponse(events=events, total=total)


@router.get("/{event_id}", response_model=EventResponse)
def get_event(event_id: int, db: Session = Depends(get_db)):
    """Get a specific event by ID."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    return event


@router.delete("/{event_id}")
def delete_event(event_id: int, db: Session = Depends(get_db)):
    """Delete a specific event."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")

    db.delete(event)
    db.commit()
    return {"message": f"Event '{event.title}' deleted successfully"}


@router.get("/calendar/{calendar_id}", response_model=EventListResponse)
def list_calendar_events(
    calendar_id: int,
    start_after: Optional[datetime] = Query(None),
    start_before: Optional[datetime] = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """List all events for a specific calendar."""
    # Verify calendar exists
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        raise HTTPException(status_code=404, detail="Calendar not found")

    query = db.query(Event).filter(Event.calendar_id == calendar_id)

    if start_after is not None:
        query = query.filter(Event.start_time >= start_after)

    if start_before is not None:
        query = query.filter(Event.start_time <= start_before)

    total = query.count()
    events = query.order_by(Event.start_time).offset(offset).limit(limit).all()

    return EventListResponse(events=events, total=total)
