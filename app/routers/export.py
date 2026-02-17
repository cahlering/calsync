"""ICS export endpoints."""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.calendar import Calendar
from app.services import ics_exporter

router = APIRouter(prefix="/export", tags=["export"])


@router.get("/calendar/{calendar_id}")
def export_calendar(
    calendar_id: int,
    db: Session = Depends(get_db),
):
    """
    Export a single calendar as an ICS file.
    """
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        raise HTTPException(status_code=404, detail="Calendar not found")

    try:
        content = ics_exporter.export_calendar(db, calendar_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Export failed: {str(e)}")

    filename = f"{calendar.name.replace(' ', '_')}.ics"

    return Response(
        content=content,
        media_type="text/calendar",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/all")
def export_all_calendars(
    name: str = Query("CalSync_Export", description="Name for the exported calendar"),
    enabled_only: bool = Query(True, description="Only include enabled calendars"),
    db: Session = Depends(get_db),
):
    """
    Export all calendars merged into a single ICS file.
    """
    try:
        content = ics_exporter.export_all_calendars(
            db,
            calendar_name=name,
            enabled_only=enabled_only,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Export failed: {str(e)}")

    filename = f"{name.replace(' ', '_')}.ics"

    return Response(
        content=content,
        media_type="text/calendar",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/filtered")
def export_filtered_events(
    name: str = Query("CalSync_Export", description="Name for the exported calendar"),
    calendar_ids: Optional[str] = Query(None, description="Comma-separated calendar IDs"),
    start_after: Optional[str] = Query(None, description="ISO date (YYYY-MM-DD)"),
    start_before: Optional[str] = Query(None, description="ISO date (YYYY-MM-DD)"),
    search: Optional[str] = Query(None, description="Search term"),
    db: Session = Depends(get_db),
):
    """
    Export events matching filter criteria.
    """
    # Parse calendar IDs
    cal_ids = None
    if calendar_ids:
        try:
            cal_ids = [int(x.strip()) for x in calendar_ids.split(",")]
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid calendar IDs")

    # Parse dates
    start_after_dt = None
    start_before_dt = None

    if start_after:
        try:
            start_after_dt = datetime.fromisoformat(start_after)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid start_after date")

    if start_before:
        try:
            start_before_dt = datetime.fromisoformat(start_before)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid start_before date")

    try:
        content = ics_exporter.export_events_by_filter(
            db,
            calendar_name=name,
            calendar_ids=cal_ids,
            start_after=start_after_dt,
            start_before=start_before_dt,
            search=search,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Export failed: {str(e)}")

    filename = f"{name.replace(' ', '_')}.ics"

    return Response(
        content=content,
        media_type="text/calendar",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
