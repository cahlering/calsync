"""Calendar management endpoints."""

from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.calendar import Calendar, SourceType
from app.models.event import Event
from app.schemas import (
    CalendarCreate,
    CalendarResponse,
    CalendarListResponse,
    ICSUploadResponse,
)
from app.services.ics_parser import parse_ics_content

router = APIRouter(prefix="/calendars", tags=["calendars"])


def calendar_to_response(calendar: Calendar, db: Session) -> CalendarResponse:
    """Convert Calendar model to response schema with event count."""
    event_count = db.query(func.count(Event.id)).filter(
        Event.calendar_id == calendar.id
    ).scalar()

    return CalendarResponse(
        id=calendar.id,
        name=calendar.name,
        source_type=calendar.source_type,
        color=calendar.color,
        enabled=calendar.enabled,
        last_synced=calendar.last_synced,
        created_at=calendar.created_at,
        event_count=event_count,
    )


@router.get("", response_model=CalendarListResponse)
def list_calendars(db: Session = Depends(get_db)):
    """List all connected calendars."""
    calendars = db.query(Calendar).all()
    return CalendarListResponse(
        calendars=[calendar_to_response(c, db) for c in calendars],
        total=len(calendars),
    )


@router.get("/{calendar_id}", response_model=CalendarResponse)
def get_calendar(calendar_id: int, db: Session = Depends(get_db)):
    """Get a specific calendar by ID."""
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        raise HTTPException(status_code=404, detail="Calendar not found")
    return calendar_to_response(calendar, db)


@router.post("", response_model=CalendarResponse)
def create_calendar(calendar: CalendarCreate, db: Session = Depends(get_db)):
    """Create a new calendar source."""
    db_calendar = Calendar(**calendar.model_dump())
    db.add(db_calendar)
    db.commit()
    db.refresh(db_calendar)
    return calendar_to_response(db_calendar, db)


@router.delete("/{calendar_id}")
def delete_calendar(calendar_id: int, db: Session = Depends(get_db)):
    """Delete a calendar and all its events."""
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        raise HTTPException(status_code=404, detail="Calendar not found")

    db.delete(calendar)
    db.commit()
    return {"message": f"Calendar '{calendar.name}' deleted successfully"}


@router.post("/upload", response_model=ICSUploadResponse)
async def upload_ics(
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    color: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """
    Upload an ICS file and create a calendar with its events.

    - **file**: The .ics file to upload
    - **name**: Optional display name (defaults to filename)
    - **color**: Optional hex color code (e.g., #3498db)
    """
    # Validate file type
    if not file.filename.endswith(".ics"):
        raise HTTPException(
            status_code=400,
            detail="Invalid file type. Please upload an .ics file",
        )

    # Read file content
    content = await file.read()

    # Create calendar entry
    calendar_name = name or Path(file.filename).stem
    calendar = Calendar(
        name=calendar_name,
        source_type=SourceType.ICS_FILE,
        color=color,
        last_synced=datetime.utcnow(),
    )
    db.add(calendar)
    db.commit()
    db.refresh(calendar)

    # Save file to uploads directory
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    file_path = settings.upload_dir / f"{calendar.id}_{file.filename}"
    with open(file_path, "wb") as f:
        f.write(content)

    calendar.file_path = str(file_path)
    db.commit()

    # Parse and import events
    try:
        event_data_list = parse_ics_content(content, calendar.id)
    except Exception as e:
        # Cleanup on parse failure
        db.delete(calendar)
        db.commit()
        file_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=400,
            detail=f"Failed to parse ICS file: {str(e)}",
        )

    # Create event records
    events_imported = 0
    for event_data in event_data_list:
        event = Event(**event_data)
        db.add(event)
        events_imported += 1

    db.commit()

    return ICSUploadResponse(
        calendar_id=calendar.id,
        calendar_name=calendar.name,
        events_imported=events_imported,
        message=f"Successfully imported {events_imported} events from '{file.filename}'",
    )


@router.post("/{calendar_id}/sync")
def sync_calendar(calendar_id: int, db: Session = Depends(get_db)):
    """
    Re-sync a calendar from its source.

    For ICS files, this re-reads the file. For API-based sources, this fetches
    latest events from the remote API.
    """
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        raise HTTPException(status_code=404, detail="Calendar not found")

    if calendar.source_type == SourceType.ICS_FILE:
        if not calendar.file_path or not Path(calendar.file_path).exists():
            raise HTTPException(
                status_code=400,
                detail="ICS file not found. Please re-upload the file.",
            )

        # Re-parse the file
        with open(calendar.file_path, "rb") as f:
            content = f.read()

        event_data_list = parse_ics_content(content, calendar.id)

        # Get existing events for this calendar
        existing_events = {e.uid: e for e in db.query(Event).filter(
            Event.calendar_id == calendar_id
        ).all()}

        added = 0
        updated = 0
        unchanged = 0

        for event_data in event_data_list:
            uid = event_data["uid"]
            if uid in existing_events:
                existing = existing_events[uid]
                if existing.checksum != event_data["checksum"]:
                    # Update changed event
                    for key, value in event_data.items():
                        setattr(existing, key, value)
                    updated += 1
                else:
                    unchanged += 1
                del existing_events[uid]
            else:
                # Add new event
                event = Event(**event_data)
                db.add(event)
                added += 1

        # Remove events no longer in file
        removed = len(existing_events)
        for event in existing_events.values():
            db.delete(event)

        calendar.last_synced = datetime.utcnow()
        db.commit()

        return {
            "message": "Sync completed",
            "added": added,
            "updated": updated,
            "unchanged": unchanged,
            "removed": removed,
        }

    else:
        # TODO: Implement sync for API-based sources
        raise HTTPException(
            status_code=501,
            detail=f"Sync not yet implemented for {calendar.source_type.value} calendars",
        )
