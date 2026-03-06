"""Web routes for serving HTML templates."""

from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.calendar import Calendar, SourceType
from app.models.event import Event
from app.models.conflict import Conflict, ConflictStatus
from app.services.ics_parser import parse_ics_content

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


def get_calendar_with_count(db: Session, calendar: Calendar) -> dict:
    """Convert calendar to dict with event count."""
    event_count = db.query(func.count(Event.id)).filter(
        Event.calendar_id == calendar.id
    ).scalar()
    return {
        "id": calendar.id,
        "name": calendar.name,
        "source_type": calendar.source_type.value,
        "color": calendar.color,
        "enabled": calendar.enabled,
        "last_synced": calendar.last_synced,
        "created_at": calendar.created_at,
        "event_count": event_count,
    }


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, db: Session = Depends(get_db)):
    """Dashboard page."""
    # Get stats
    calendar_count = db.query(func.count(Calendar.id)).scalar()
    event_count = db.query(func.count(Event.id)).scalar()
    conflict_count = db.query(func.count(Conflict.id)).filter(
        Conflict.status == ConflictStatus.PENDING
    ).scalar()

    # Get calendars
    calendars = db.query(Calendar).all()
    calendars_data = [get_calendar_with_count(db, c) for c in calendars]

    # Get upcoming events (next 7 days)
    now = datetime.utcnow()
    next_week = now + timedelta(days=7)
    upcoming = db.query(Event).filter(
        Event.start_time >= now,
        Event.start_time <= next_week
    ).order_by(Event.start_time).limit(10).all()

    # Add calendar info to events
    calendar_map = {c.id: c for c in calendars}
    upcoming_events = []
    for event in upcoming:
        cal = calendar_map.get(event.calendar_id)
        upcoming_events.append({
            "id": event.id,
            "title": event.title,
            "start_time": event.start_time,
            "end_time": event.end_time,
            "all_day": event.all_day,
            "location": event.location,
            "calendar_color": cal.color if cal else None,
            "calendar_name": cal.name if cal else "Unknown",
        })

    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "active_page": "dashboard",
        "stats": {
            "calendars": calendar_count,
            "events": event_count,
            "conflicts": conflict_count,
        },
        "calendars": calendars_data,
        "upcoming_events": upcoming_events,
    })


@router.get("/calendars", response_class=HTMLResponse)
async def calendars_page(
    request: Request,
    message: Optional[str] = None,
    error: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Calendars management page."""
    import json
    from app.services import google_cal

    calendars = db.query(Calendar).order_by(Calendar.created_at.desc()).all()
    calendars_data = [get_calendar_with_count(db, c) for c in calendars]

    # Check if Google OAuth is configured
    google_configured = bool(settings.google_client_id and settings.google_client_secret)

    # Google calendars for the "import to Google" form
    google_calendars = [c for c in calendars_data if c["source_type"] == SourceType.GOOGLE.value]

    # Fetch available Google calendars if an account is already connected
    available_google_calendars = []
    existing_google = db.query(Calendar).filter(
        Calendar.source_type == SourceType.GOOGLE
    ).first()
    if existing_google and existing_google.credentials:
        try:
            credentials_data = json.loads(existing_google.credentials)
            credentials_data, refreshed = google_cal.refresh_credentials_if_needed(credentials_data)
            if refreshed:
                existing_google.credentials = json.dumps(credentials_data)
                db.commit()
            imported_ids = {
                c.external_id for c in db.query(Calendar).filter(
                    Calendar.source_type == SourceType.GOOGLE
                ).all()
            }
            for cal in google_cal.list_google_calendars(credentials_data):
                if cal["id"] not in imported_ids:
                    available_google_calendars.append(cal)
        except Exception:
            pass

    return templates.TemplateResponse("calendars.html", {
        "request": request,
        "active_page": "calendars",
        "calendars": calendars_data,
        "message": message,
        "error": error,
        "google_configured": google_configured,
        "available_google_calendars": available_google_calendars,
        "google_calendars": google_calendars,
    })


@router.post("/calendars/url/to-google")
async def import_url_to_google_calendar(
    request: Request,
    url: str = Form(...),
    calendar_id: int = Form(...),
    db: Session = Depends(get_db),
):
    """Fetch a webcal/iCal URL and write its events into a Google Calendar."""
    import httpx
    import json
    from app.services import google_cal
    from app.services.ics_parser import parse_ics_content

    calendar = db.query(Calendar).filter(
        Calendar.id == calendar_id,
        Calendar.source_type == SourceType.GOOGLE,
    ).first()
    if not calendar or not calendar.credentials or not calendar.external_id:
        return RedirectResponse(url="/calendars?error=Google+Calendar+not+found", status_code=303)

    if not url.startswith(("http://", "https://", "webcal://")):
        return RedirectResponse(url="/calendars?error=Invalid+URL", status_code=303)

    fetch_url = url.replace("webcal://", "https://", 1)

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
            response = await client.get(fetch_url)
            response.raise_for_status()
            content = response.content
    except Exception as e:
        return RedirectResponse(
            url=f"/calendars?error=Failed+to+fetch+URL:+{str(e)}", status_code=303
        )

    try:
        events = parse_ics_content(content, calendar.id)
    except Exception as e:
        return RedirectResponse(
            url=f"/calendars?error=Failed+to+parse+calendar:+{str(e)}", status_code=303
        )

    credentials_data = json.loads(calendar.credentials)
    credentials_data, refreshed = google_cal.refresh_credentials_if_needed(credentials_data)
    if refreshed:
        calendar.credentials = json.dumps(credentials_data)
        db.commit()

    try:
        inserted, skipped = google_cal.import_events_to_google(
            credentials_data, calendar.external_id, events
        )
    except Exception as e:
        return RedirectResponse(
            url=f"/calendars?error=Failed+to+write+to+Google+Calendar:+{str(e)}", status_code=303
        )

    return RedirectResponse(
        url=f"/calendars?message={inserted}+events+added+to+{calendar.name},+{skipped}+skipped",
        status_code=303,
    )


@router.post("/calendars/url")
async def import_calendar_url(
    request: Request,
    url: str = Form(...),
    name: Optional[str] = Form(None),
    color: Optional[str] = Form("#3498db"),
    db: Session = Depends(get_db),
):
    """Handle iCal URL import from web form."""
    import httpx

    if not url.startswith(("http://", "https://", "webcal://")):
        return RedirectResponse(
            url="/calendars?error=Invalid+URL.+Must+start+with+http,+https,+or+webcal.",
            status_code=303,
        )

    # webcal:// is just http:// in disguise
    fetch_url = url.replace("webcal://", "https://", 1)

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
            response = await client.get(fetch_url)
            response.raise_for_status()
            content = response.content
    except Exception as e:
        return RedirectResponse(
            url=f"/calendars?error=Failed+to+fetch+URL:+{str(e)}",
            status_code=303,
        )

    calendar_name = name or fetch_url.rstrip("/").split("/")[-1].replace(".ics", "") or "URL Calendar"

    calendar = Calendar(
        name=calendar_name,
        source_type=SourceType.ICS_URL,
        file_path=url,
        color=color,
        last_synced=datetime.utcnow(),
    )
    db.add(calendar)
    db.commit()
    db.refresh(calendar)

    try:
        events_data = parse_ics_content(content, calendar.id)
        for event_data in events_data:
            db.add(Event(**event_data))
        db.commit()
    except Exception as e:
        db.delete(calendar)
        db.commit()
        return RedirectResponse(
            url=f"/calendars?error=Failed+to+parse+calendar:+{str(e)}",
            status_code=303,
        )

    return RedirectResponse(
        url=f"/calendars?message=Imported+{len(events_data)}+events+from+{calendar_name}",
        status_code=303,
    )


@router.post("/calendars/upload")
async def upload_calendar(
    request: Request,
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    color: Optional[str] = Form("#3498db"),
    db: Session = Depends(get_db),
):
    """Handle ICS file upload from web form."""
    if not file.filename.endswith(".ics"):
        return RedirectResponse(
            url="/calendars?error=Please+upload+a+valid+.ics+file",
            status_code=303,
        )

    content = await file.read()
    calendar_name = name or file.filename.rsplit(".", 1)[0]

    # Create calendar
    calendar = Calendar(
        name=calendar_name,
        source_type=SourceType.ICS_FILE,
        color=color,
        last_synced=datetime.utcnow(),
    )
    db.add(calendar)
    db.commit()
    db.refresh(calendar)

    # Save file
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    file_path = settings.upload_dir / f"{calendar.id}_{file.filename}"
    with open(file_path, "wb") as f:
        f.write(content)
    calendar.file_path = str(file_path)

    # Parse events
    try:
        events_data = parse_ics_content(content, calendar.id)
        for event_data in events_data:
            db.add(Event(**event_data))
        db.commit()
    except Exception as e:
        db.delete(calendar)
        db.commit()
        file_path.unlink(missing_ok=True)
        return RedirectResponse(
            url=f"/calendars?error=Failed+to+parse+ICS+file:+{str(e)}",
            status_code=303,
        )

    return RedirectResponse(
        url=f"/calendars?message=Imported+{len(events_data)}+events+from+{calendar_name}",
        status_code=303,
    )


@router.post("/calendars/{calendar_id}/sync")
async def sync_calendar(calendar_id: int, db: Session = Depends(get_db)):
    """Re-sync a calendar."""
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        return RedirectResponse(url="/calendars?error=Calendar+not+found", status_code=303)

    events_data = []

    if calendar.source_type == SourceType.ICS_URL:
        if not calendar.file_path:
            return RedirectResponse(
                url="/calendars?error=Calendar+URL+not+set",
                status_code=303,
            )
        import httpx
        fetch_url = calendar.file_path.replace("webcal://", "https://", 1)
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
                response = await client.get(fetch_url)
                response.raise_for_status()
                content = response.content
        except Exception as e:
            return RedirectResponse(
                url=f"/calendars?error=Failed+to+fetch+URL:+{str(e)}",
                status_code=303,
            )
        events_data = parse_ics_content(content, calendar.id)

    elif calendar.source_type == SourceType.ICS_FILE:
        if not calendar.file_path:
            return RedirectResponse(
                url="/calendars?error=ICS+file+path+not+set",
                status_code=303,
            )
        from pathlib import Path
        if not Path(calendar.file_path).exists():
            return RedirectResponse(
                url="/calendars?error=ICS+file+not+found",
                status_code=303,
            )

        with open(calendar.file_path, "rb") as f:
            content = f.read()

        events_data = parse_ics_content(content, calendar.id)

    elif calendar.source_type == SourceType.GOOGLE:
        if not calendar.credentials or not calendar.external_id:
            return RedirectResponse(
                url="/calendars?error=Google+Calendar+not+properly+configured",
                status_code=303,
            )

        import json
        from app.services import google_cal

        try:
            credentials_data = json.loads(calendar.credentials)

            # Refresh credentials if needed
            credentials_data, refreshed = google_cal.refresh_credentials_if_needed(credentials_data)
            if refreshed:
                calendar.credentials = json.dumps(credentials_data)

            events_data = google_cal.fetch_google_events(
                credentials_data,
                calendar.external_id,
                calendar.id,
            )
        except Exception as e:
            return RedirectResponse(
                url=f"/calendars?error=Failed+to+sync+Google+Calendar:+{str(e)}",
                status_code=303,
            )

    else:
        return RedirectResponse(
            url="/calendars?error=Sync+not+supported+for+this+calendar+type",
            status_code=303,
        )

    # Update events in database
    existing = {e.uid: e for e in db.query(Event).filter(Event.calendar_id == calendar_id).all()}

    added, updated = 0, 0
    for event_data in events_data:
        uid = event_data["uid"]
        if uid in existing:
            if existing[uid].checksum != event_data["checksum"]:
                for k, v in event_data.items():
                    setattr(existing[uid], k, v)
                updated += 1
            del existing[uid]
        else:
            db.add(Event(**event_data))
            added += 1

    removed = len(existing)
    for event in existing.values():
        db.delete(event)

    calendar.last_synced = datetime.utcnow()
    db.commit()

    return RedirectResponse(
        url=f"/calendars?message=Synced:+{added}+added,+{updated}+updated,+{removed}+removed",
        status_code=303,
    )


@router.post("/calendars/{calendar_id}/delete")
async def delete_calendar(calendar_id: int, db: Session = Depends(get_db)):
    """Delete a calendar."""
    calendar = db.query(Calendar).filter(Calendar.id == calendar_id).first()
    if not calendar:
        return RedirectResponse(url="/calendars?error=Calendar+not+found", status_code=303)

    name = calendar.name
    db.delete(calendar)
    db.commit()

    return RedirectResponse(
        url=f"/calendars?message=Deleted+calendar:+{name}",
        status_code=303,
    )


@router.get("/events", response_class=HTMLResponse)
async def events_page(
    request: Request,
    calendar_id: Optional[int] = Query(None),
    start_after: Optional[str] = Query(None),
    start_before: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """Events listing page."""
    # Get all calendars for filter dropdown
    calendars = db.query(Calendar).all()
    calendar_map = {c.id: c for c in calendars}

    # Build query
    query = db.query(Event)

    if calendar_id:
        query = query.filter(Event.calendar_id == calendar_id)

    if start_after:
        try:
            dt = datetime.fromisoformat(start_after)
            query = query.filter(Event.start_time >= dt)
        except ValueError:
            pass

    if start_before:
        try:
            dt = datetime.fromisoformat(start_before)
            query = query.filter(Event.start_time <= dt)
        except ValueError:
            pass

    if search:
        pattern = f"%{search}%"
        query = query.filter(Event.title.ilike(pattern) | Event.description.ilike(pattern))

    total = query.count()
    events = query.order_by(Event.start_time).offset(offset).limit(limit).all()

    # Add calendar info to events
    events_data = []
    for event in events:
        cal = calendar_map.get(event.calendar_id)
        events_data.append({
            "id": event.id,
            "title": event.title,
            "description": event.description,
            "start_time": event.start_time,
            "end_time": event.end_time,
            "all_day": event.all_day,
            "location": event.location,
            "recurrence_rule": event.recurrence_rule,
            "calendar_color": cal.color if cal else None,
            "calendar_name": cal.name if cal else "Unknown",
        })

    # Build query string for pagination
    params = {}
    if calendar_id:
        params["calendar_id"] = calendar_id
    if start_after:
        params["start_after"] = start_after
    if start_before:
        params["start_before"] = start_before
    if search:
        params["search"] = search
    query_string = urlencode(params)

    calendar_name = None
    if calendar_id and calendar_id in calendar_map:
        calendar_name = calendar_map[calendar_id].name

    return templates.TemplateResponse("events.html", {
        "request": request,
        "active_page": "events",
        "events": events_data,
        "calendars": [get_calendar_with_count(db, c) for c in calendars],
        "total": total,
        "offset": offset,
        "limit": limit,
        "selected_calendar": calendar_id,
        "calendar_name": calendar_name,
        "start_after": start_after,
        "start_before": start_before,
        "search": search,
        "query_string": query_string,
    })


@router.get("/conflicts", response_class=HTMLResponse)
async def conflicts_page(request: Request, db: Session = Depends(get_db)):
    """Conflicts resolution page."""
    conflicts = db.query(Conflict).filter(
        Conflict.status == ConflictStatus.PENDING
    ).order_by(Conflict.created_at.desc()).all()

    # Get calendar info for events
    calendar_map = {c.id: c for c in db.query(Calendar).all()}

    conflicts_data = []
    for conflict in conflicts:
        event_a = conflict.event_a
        event_b = conflict.event_b
        cal_a = calendar_map.get(event_a.calendar_id)
        cal_b = calendar_map.get(event_b.calendar_id)

        conflicts_data.append({
            "id": conflict.id,
            "conflict_type": conflict.conflict_type.value,
            "created_at": conflict.created_at,
            "event_a": {
                "id": event_a.id,
                "title": event_a.title,
                "start_time": event_a.start_time,
                "end_time": event_a.end_time,
                "location": event_a.location,
                "calendar_color": cal_a.color if cal_a else None,
            },
            "event_b": {
                "id": event_b.id,
                "title": event_b.title,
                "start_time": event_b.start_time,
                "end_time": event_b.end_time,
                "location": event_b.location,
                "calendar_color": cal_b.color if cal_b else None,
            },
        })

    return templates.TemplateResponse("conflicts.html", {
        "request": request,
        "active_page": "conflicts",
        "conflicts": conflicts_data,
    })


@router.post("/conflicts/{conflict_id}/resolve")
async def resolve_conflict(
    conflict_id: int,
    resolution: str = Form(...),
    db: Session = Depends(get_db),
):
    """Resolve a conflict."""
    conflict = db.query(Conflict).filter(Conflict.id == conflict_id).first()
    if not conflict:
        return RedirectResponse(url="/conflicts?error=Conflict+not+found", status_code=303)

    try:
        conflict.status = ConflictStatus(resolution)
        conflict.resolved_at = datetime.utcnow()
        db.commit()
    except ValueError:
        return RedirectResponse(url="/conflicts?error=Invalid+resolution", status_code=303)

    return RedirectResponse(url="/conflicts?message=Conflict+resolved", status_code=303)


@router.get("/events/{event_id}", response_class=HTMLResponse)
async def event_detail_page(event_id: int, request: Request, db: Session = Depends(get_db)):
    """Event detail page."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        return RedirectResponse(url="/events?error=Event+not+found", status_code=303)

    calendar = db.query(Calendar).filter(Calendar.id == event.calendar_id).first()

    # Check for conflicts involving this event
    conflicts = db.query(Conflict).filter(
        ((Conflict.event_a_id == event_id) | (Conflict.event_b_id == event_id)) &
        (Conflict.status == ConflictStatus.PENDING)
    ).all()

    event_data = {
        "id": event.id,
        "uid": event.uid,
        "title": event.title,
        "description": event.description,
        "location": event.location,
        "start_time": event.start_time,
        "end_time": event.end_time,
        "all_day": event.all_day,
        "timezone": event.timezone,
        "recurrence_rule": event.recurrence_rule,
        "last_modified": event.last_modified,
        "created_at": event.created_at,
        "checksum": event.checksum,
        "calendar_id": event.calendar_id,
        "calendar_name": calendar.name if calendar else "Unknown",
        "calendar_color": calendar.color if calendar else None,
    }

    return templates.TemplateResponse("event_detail.html", {
        "request": request,
        "active_page": "events",
        "event": event_data,
        "conflicts": conflicts,
    })


@router.post("/events/{event_id}/delete")
async def delete_event_web(event_id: int, db: Session = Depends(get_db)):
    """Delete an event from web UI."""
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        return RedirectResponse(url="/events?error=Event+not+found", status_code=303)

    title = event.title
    db.delete(event)
    db.commit()

    return RedirectResponse(
        url=f"/events?message=Deleted+event:+{title}",
        status_code=303,
    )


@router.post("/sync/all")
async def sync_all_calendars_web(db: Session = Depends(get_db)):
    """Sync all calendars from web UI."""
    from app.services import sync_engine

    results = sync_engine.sync_all_calendars(db, enabled_only=True)

    total_added = sum(r.added for r in results)
    total_updated = sum(r.updated for r in results)
    total_removed = sum(r.removed for r in results)

    message = f"Synced+{len(results)}+calendars:+{total_added}+added,+{total_updated}+updated,+{total_removed}+removed"
    return RedirectResponse(url=f"/?message={message}", status_code=303)


@router.post("/sync/detect-conflicts")
async def detect_conflicts_web(db: Session = Depends(get_db)):
    """Run conflict detection from web UI."""
    from app.services import conflict_detector

    result = conflict_detector.run_conflict_detection(db)

    if result["new_conflicts"] > 0:
        message = f"Detected+{result['new_conflicts']}+new+conflicts.+Total+pending:+{result['total_pending']}"
        return RedirectResponse(url=f"/conflicts?message={message}", status_code=303)
    else:
        message = f"No+new+conflicts+detected.+{result['total_pending']}+pending."
        return RedirectResponse(url=f"/?message={message}", status_code=303)

