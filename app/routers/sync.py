"""Sync and conflict detection API endpoints."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.calendar import Calendar
from app.models.conflict import Conflict, ConflictStatus
from app.services import sync_engine, conflict_detector

router = APIRouter(prefix="/sync", tags=["sync"])


@router.get("/status")
def get_sync_status(db: Session = Depends(get_db)):
    """Get overall sync status for all calendars."""
    return sync_engine.get_sync_status(db)


@router.post("/all")
def sync_all_calendars(
    enabled_only: bool = Query(True, description="Only sync enabled calendars"),
    db: Session = Depends(get_db),
):
    """
    Synchronize all calendars with their sources.

    Returns sync results for each calendar.
    """
    results = sync_engine.sync_all_calendars(db, enabled_only=enabled_only)
    return {
        "synced": len(results),
        "results": [r.to_dict() for r in results],
        "total_added": sum(r.added for r in results),
        "total_updated": sum(r.updated for r in results),
        "total_removed": sum(r.removed for r in results),
    }


@router.post("/calendar/{calendar_id}")
def sync_single_calendar(calendar_id: int, db: Session = Depends(get_db)):
    """Synchronize a specific calendar."""
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        raise HTTPException(status_code=404, detail="Calendar not found")

    result = sync_engine.sync_calendar(db, calendar)
    return result.to_dict()


@router.post("/detect-conflicts")
def detect_conflicts(
    detect_overlaps: bool = Query(True, description="Detect time overlaps"),
    detect_duplicates: bool = Query(True, description="Detect duplicate events"),
    detect_mismatches: bool = Query(True, description="Detect field mismatches"),
    db: Session = Depends(get_db),
):
    """
    Run conflict detection across all calendars.

    Detects:
    - Duplicate events across calendars
    - Time overlaps between events
    - Field mismatches for same event in different calendars
    """
    result = conflict_detector.run_conflict_detection(db)
    return result


@router.get("/conflicts")
def list_conflicts(
    status: Optional[str] = Query(None, description="Filter by status (pending, resolved_a, resolved_b, merged, ignored)"),
    conflict_type: Optional[str] = Query(None, description="Filter by type (duplicate, time_overlap, field_mismatch)"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """List conflicts with optional filtering."""
    query = db.query(Conflict)

    if status:
        try:
            status_enum = ConflictStatus(status)
            query = query.filter(Conflict.status == status_enum)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")

    if conflict_type:
        from app.models.conflict import ConflictType
        try:
            type_enum = ConflictType(conflict_type)
            query = query.filter(Conflict.conflict_type == type_enum)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid conflict type: {conflict_type}")

    total = query.count()
    conflicts = query.order_by(Conflict.created_at.desc()).offset(offset).limit(limit).all()

    return {
        "total": total,
        "conflicts": [
            {
                "id": c.id,
                "event_a_id": c.event_a_id,
                "event_b_id": c.event_b_id,
                "conflict_type": c.conflict_type.value,
                "status": c.status.value,
                "differences": c.differences,
                "created_at": c.created_at.isoformat(),
                "resolved_at": c.resolved_at.isoformat() if c.resolved_at else None,
            }
            for c in conflicts
        ],
    }


@router.get("/conflicts/summary")
def get_conflict_summary(db: Session = Depends(get_db)):
    """Get a summary of all conflicts."""
    return conflict_detector.get_conflict_summary(db)


@router.post("/conflicts/{conflict_id}/resolve")
def resolve_conflict(
    conflict_id: int,
    resolution: str = Query(..., description="Resolution: resolved_a, resolved_b, merged, ignored"),
    notes: Optional[str] = Query(None, description="Optional resolution notes"),
    db: Session = Depends(get_db),
):
    """
    Resolve a conflict.

    - resolved_a: Keep event A (delete B for duplicates)
    - resolved_b: Keep event B (delete A for duplicates)
    - merged: Events were merged manually
    - ignored: Ignore this conflict
    """
    try:
        resolution_enum = ConflictStatus(resolution)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid resolution: {resolution}")

    if resolution_enum == ConflictStatus.PENDING:
        raise HTTPException(status_code=400, detail="Cannot set status to pending")

    success = conflict_detector.resolve_conflict(db, conflict_id, resolution_enum, notes)
    if not success:
        raise HTTPException(status_code=404, detail="Conflict not found")

    return {"message": "Conflict resolved", "resolution": resolution}


@router.post("/sync-and-detect")
def sync_and_detect_conflicts(
    enabled_only: bool = Query(True),
    db: Session = Depends(get_db),
):
    """
    Convenience endpoint that syncs all calendars and then runs conflict detection.
    """
    # Sync all calendars
    sync_results = sync_engine.sync_all_calendars(db, enabled_only=enabled_only)

    # Run conflict detection
    conflict_result = conflict_detector.run_conflict_detection(db)

    return {
        "sync": {
            "synced": len(sync_results),
            "total_added": sum(r.added for r in sync_results),
            "total_updated": sum(r.updated for r in sync_results),
            "total_removed": sum(r.removed for r in sync_results),
        },
        "conflicts": conflict_result,
    }


# Scheduler endpoints
@router.get("/scheduler/status")
def get_scheduler_status():
    """Get background scheduler status."""
    from app.services import scheduler
    return scheduler.get_scheduler_status()


@router.post("/scheduler/start")
def start_scheduler(
    interval_minutes: int = Query(30, ge=1, le=1440, description="Sync interval in minutes"),
):
    """Start the background scheduler."""
    from app.services import scheduler

    status = scheduler.get_scheduler_status()
    if status["running"]:
        raise HTTPException(status_code=400, detail="Scheduler already running")

    scheduler.start_scheduler(interval_minutes)
    return {"message": f"Scheduler started with {interval_minutes} minute interval"}


@router.post("/scheduler/stop")
def stop_scheduler():
    """Stop the background scheduler."""
    from app.services import scheduler

    status = scheduler.get_scheduler_status()
    if not status["running"]:
        raise HTTPException(status_code=400, detail="Scheduler not running")

    scheduler.stop_scheduler()
    return {"message": "Scheduler stopped"}
