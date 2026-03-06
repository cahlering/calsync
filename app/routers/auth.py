"""OAuth authentication routes."""

import json
import secrets
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.calendar import Calendar, SourceType
from app.models.event import Event
from app.services import google_cal

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/google/debug")
async def google_auth_debug():
    """Temporary debug endpoint to inspect the OAuth URL."""
    authorization_url, state = google_cal.get_authorization_url()
    import urllib.parse
    parsed = urllib.parse.urlparse(authorization_url)
    params = urllib.parse.parse_qs(parsed.query)
    return {
        "redirect_uri": params.get("redirect_uri"),
        "client_id": params.get("client_id"),
        "scope": params.get("scope"),
    }


# In-memory state storage (use Redis in production)
oauth_states: dict[str, dict] = {}


@router.get("/google")
async def google_auth_start(request: Request):
    """
    Start Google OAuth2 flow.

    Redirects user to Google's consent screen.
    """
    if not settings.google_client_id or not settings.google_client_secret:
        return RedirectResponse(
            url="/calendars?error=Google+OAuth+not+configured.+Set+GOOGLE_CLIENT_ID+and+GOOGLE_CLIENT_SECRET+in+.env",
            status_code=303,
        )

    try:
        authorization_url, state = google_cal.get_authorization_url()

        # Store state for verification
        oauth_states[state] = {
            "created_at": datetime.utcnow().isoformat(),
            "provider": "google",
        }

        return RedirectResponse(url=authorization_url, status_code=303)

    except Exception as e:
        return RedirectResponse(
            url=f"/calendars?error=Failed+to+start+OAuth:+{str(e)}",
            status_code=303,
        )


@router.get("/google/callback")
async def google_auth_callback(
    code: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """
    Handle Google OAuth2 callback.

    Exchanges authorization code for tokens and fetches calendars.
    """
    if error:
        return RedirectResponse(
            url=f"/calendars?error=Google+authorization+failed:+{error}",
            status_code=303,
        )

    if not code or not state:
        return RedirectResponse(
            url="/calendars?error=Invalid+callback+parameters",
            status_code=303,
        )

    # Verify state
    if state not in oauth_states:
        return RedirectResponse(
            url="/calendars?error=Invalid+state+parameter.+Please+try+again.",
            status_code=303,
        )

    del oauth_states[state]  # Clean up state

    try:
        # Exchange code for credentials
        credentials_data = google_cal.exchange_code_for_credentials(code, state)

        # Fetch available calendars from Google
        google_calendars = google_cal.list_google_calendars(credentials_data)

        if not google_calendars:
            return RedirectResponse(
                url="/calendars?error=No+calendars+found+in+Google+account",
                status_code=303,
            )

        # Redirect to calendar selection page with data in session
        # For simplicity, we'll import the primary calendar automatically
        primary_cal = next(
            (c for c in google_calendars if c.get("primary")),
            google_calendars[0]
        )

        # Check if this Google calendar is already connected
        existing = db.query(Calendar).filter(
            Calendar.source_type == SourceType.GOOGLE,
            Calendar.external_id == primary_cal["id"],
        ).first()

        if existing:
            # Update credentials
            existing.credentials = json.dumps(credentials_data)
            existing.last_synced = datetime.utcnow()
            db.commit()

            return RedirectResponse(
                url=f"/calendars?message=Reconnected+to+Google+Calendar:+{primary_cal['name']}",
                status_code=303,
            )

        # Create new calendar entry
        calendar = Calendar(
            name=f"Google: {primary_cal['name']}",
            source_type=SourceType.GOOGLE,
            external_id=primary_cal["id"],
            credentials=json.dumps(credentials_data),
            color=primary_cal.get("color", "#4285F4"),
            last_synced=datetime.utcnow(),
        )
        db.add(calendar)
        db.commit()
        db.refresh(calendar)

        # Fetch and import events
        try:
            events_data = google_cal.fetch_google_events(
                credentials_data,
                primary_cal["id"],
                calendar.id,
            )

            for event_data in events_data:
                db.add(Event(**event_data))
            db.commit()

            return RedirectResponse(
                url=f"/calendars?message=Connected+Google+Calendar:+{primary_cal['name']}+({len(events_data)}+events+imported)",
                status_code=303,
            )

        except Exception as e:
            # Calendar created but events failed - still usable
            return RedirectResponse(
                url=f"/calendars?message=Connected+Google+Calendar+but+failed+to+import+events:+{str(e)}",
                status_code=303,
            )

    except Exception as e:
        return RedirectResponse(
            url=f"/calendars?error=Failed+to+connect+Google+Calendar:+{str(e)}",
            status_code=303,
        )


@router.get("/google/calendars")
async def list_google_calendars_route(
    db: Session = Depends(get_db),
):
    """
    List all available Google Calendars for the connected account.

    This can be used to add additional calendars beyond the primary one.
    """
    # Find an existing Google calendar to get credentials
    existing = db.query(Calendar).filter(
        Calendar.source_type == SourceType.GOOGLE,
    ).first()

    if not existing or not existing.credentials:
        return {"error": "No Google account connected"}

    credentials_data = json.loads(existing.credentials)

    # Refresh if needed
    credentials_data, refreshed = google_cal.refresh_credentials_if_needed(credentials_data)
    if refreshed:
        existing.credentials = json.dumps(credentials_data)
        db.commit()

    calendars = google_cal.list_google_calendars(credentials_data)

    # Mark which ones are already imported
    imported_ids = {
        c.external_id for c in db.query(Calendar).filter(
            Calendar.source_type == SourceType.GOOGLE
        ).all()
    }

    for cal in calendars:
        cal["imported"] = cal["id"] in imported_ids

    return {"calendars": calendars}


@router.post("/google/calendars/{calendar_id}/import")
async def import_google_calendar(
    calendar_id: str,
    db: Session = Depends(get_db),
):
    """
    Import an additional Google Calendar.
    """
    # Find an existing Google calendar to get credentials
    existing = db.query(Calendar).filter(
        Calendar.source_type == SourceType.GOOGLE,
    ).first()

    if not existing or not existing.credentials:
        return RedirectResponse(
            url="/calendars?error=No+Google+account+connected",
            status_code=303,
        )

    # Check if already imported
    already_imported = db.query(Calendar).filter(
        Calendar.source_type == SourceType.GOOGLE,
        Calendar.external_id == calendar_id,
    ).first()

    if already_imported:
        return RedirectResponse(
            url="/calendars?error=Calendar+already+imported",
            status_code=303,
        )

    credentials_data = json.loads(existing.credentials)

    # Refresh if needed
    credentials_data, refreshed = google_cal.refresh_credentials_if_needed(credentials_data)
    if refreshed:
        existing.credentials = json.dumps(credentials_data)
        db.commit()

    # Get calendar info
    google_calendars = google_cal.list_google_calendars(credentials_data)
    cal_info = next((c for c in google_calendars if c["id"] == calendar_id), None)

    if not cal_info:
        return RedirectResponse(
            url="/calendars?error=Calendar+not+found",
            status_code=303,
        )

    # Create calendar entry
    calendar = Calendar(
        name=f"Google: {cal_info['name']}",
        source_type=SourceType.GOOGLE,
        external_id=calendar_id,
        credentials=json.dumps(credentials_data),
        color=cal_info.get("color", "#4285F4"),
        last_synced=datetime.utcnow(),
    )
    db.add(calendar)
    db.commit()
    db.refresh(calendar)

    # Fetch events
    events_data = google_cal.fetch_google_events(
        credentials_data,
        calendar_id,
        calendar.id,
    )

    for event_data in events_data:
        db.add(Event(**event_data))
    db.commit()

    return RedirectResponse(
        url=f"/calendars?message=Imported+{cal_info['name']}+({len(events_data)}+events)",
        status_code=303,
    )
