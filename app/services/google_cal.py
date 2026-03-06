"""Google Calendar integration service."""

import hashlib
import json
from datetime import datetime, timezone
from typing import Optional

from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config import settings

# OAuth2 scopes for Google Calendar
SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]


def get_oauth_flow(state: Optional[str] = None) -> Flow:
    """
    Create OAuth2 flow for Google Calendar authorization.

    Args:
        state: Optional state parameter for CSRF protection

    Returns:
        Configured OAuth2 Flow object
    """
    client_config = {
        "web": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.google_redirect_uri],
        }
    }

    flow = Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        redirect_uri=settings.google_redirect_uri,
    )

    if state:
        flow.state = state

    return flow


def get_authorization_url() -> tuple[str, str]:
    """
    Get the Google OAuth2 authorization URL.

    Returns:
        Tuple of (authorization_url, state)
    """
    flow = get_oauth_flow()
    authorization_url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
    )
    return authorization_url, state


def exchange_code_for_credentials(code: str, state: str) -> dict:
    """
    Exchange authorization code for credentials.

    Args:
        code: Authorization code from callback
        state: State parameter for verification

    Returns:
        Dictionary containing credentials data
    """
    flow = get_oauth_flow(state=state)
    flow.fetch_token(code=code)

    credentials = flow.credentials
    return {
        "token": credentials.token,
        "refresh_token": credentials.refresh_token,
        "token_uri": credentials.token_uri,
        "client_id": credentials.client_id,
        "client_secret": credentials.client_secret,
        "scopes": list(credentials.scopes),
        "expiry": credentials.expiry.isoformat() if credentials.expiry else None,
    }


def get_credentials_from_data(credentials_data: dict) -> Credentials:
    """
    Reconstruct Credentials object from stored data.

    Args:
        credentials_data: Dictionary containing credentials

    Returns:
        Google Credentials object
    """
    expiry = None
    if credentials_data.get("expiry"):
        expiry = datetime.fromisoformat(credentials_data["expiry"])

    return Credentials(
        token=credentials_data["token"],
        refresh_token=credentials_data.get("refresh_token"),
        token_uri=credentials_data.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=credentials_data.get("client_id", settings.google_client_id),
        client_secret=credentials_data.get("client_secret", settings.google_client_secret),
        scopes=credentials_data.get("scopes", SCOPES),
        expiry=expiry,
    )


def get_calendar_service(credentials: Credentials):
    """
    Build Google Calendar API service.

    Args:
        credentials: Google Credentials object

    Returns:
        Google Calendar API service
    """
    return build("calendar", "v3", credentials=credentials)


def list_google_calendars(credentials_data: dict) -> list[dict]:
    """
    List all calendars from Google Calendar.

    Args:
        credentials_data: Stored credentials dictionary

    Returns:
        List of calendar dictionaries
    """
    credentials = get_credentials_from_data(credentials_data)
    service = get_calendar_service(credentials)

    calendars = []
    page_token = None

    while True:
        calendar_list = service.calendarList().list(
            pageToken=page_token
        ).execute()

        for cal in calendar_list.get("items", []):
            calendars.append({
                "id": cal["id"],
                "name": cal.get("summary", "Untitled"),
                "description": cal.get("description"),
                "color": cal.get("backgroundColor"),
                "primary": cal.get("primary", False),
                "access_role": cal.get("accessRole"),
            })

        page_token = calendar_list.get("nextPageToken")
        if not page_token:
            break

    return calendars


def fetch_google_events(
    credentials_data: dict,
    calendar_id: str,
    internal_calendar_id: int,
    time_min: Optional[datetime] = None,
    time_max: Optional[datetime] = None,
    max_results: int = 2500,
) -> list[dict]:
    """
    Fetch events from a Google Calendar.

    Args:
        credentials_data: Stored credentials dictionary
        calendar_id: Google Calendar ID (email format)
        internal_calendar_id: Our internal calendar ID
        time_min: Minimum start time for events
        time_max: Maximum start time for events
        max_results: Maximum number of events to fetch

    Returns:
        List of event dictionaries ready for Event model
    """
    credentials = get_credentials_from_data(credentials_data)
    service = get_calendar_service(credentials)

    # Default to fetching events from 1 year ago to 1 year ahead
    if time_min is None:
        time_min = datetime.now(timezone.utc).replace(
            year=datetime.now().year - 1
        )
    if time_max is None:
        time_max = datetime.now(timezone.utc).replace(
            year=datetime.now().year + 1
        )

    events = []
    page_token = None

    while len(events) < max_results:
        try:
            events_result = service.events().list(
                calendarId=calendar_id,
                timeMin=time_min.isoformat(),
                timeMax=time_max.isoformat(),
                maxResults=min(250, max_results - len(events)),
                singleEvents=True,  # Expand recurring events
                orderBy="startTime",
                pageToken=page_token,
            ).execute()
        except HttpError as e:
            if e.resp.status == 404:
                raise ValueError(f"Calendar not found: {calendar_id}")
            raise

        for event in events_result.get("items", []):
            parsed = parse_google_event(event, internal_calendar_id)
            if parsed:
                events.append(parsed)

        page_token = events_result.get("nextPageToken")
        if not page_token:
            break

    return events


def parse_google_event(event: dict, calendar_id: int) -> Optional[dict]:
    """
    Parse a Google Calendar event into our Event model format.

    Args:
        event: Google Calendar event dictionary
        calendar_id: Our internal calendar ID

    Returns:
        Dictionary ready for Event model, or None if invalid
    """
    # Skip cancelled events
    if event.get("status") == "cancelled":
        return None

    # Get UID
    uid = event.get("iCalUID") or event.get("id")
    if not uid:
        return None

    # Parse start time
    start = event.get("start", {})
    if "dateTime" in start:
        start_time = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
        all_day = False
    elif "date" in start:
        start_time = datetime.strptime(start["date"], "%Y-%m-%d")
        all_day = True
    else:
        return None

    # Parse end time
    end = event.get("end", {})
    if "dateTime" in end:
        end_time = datetime.fromisoformat(end["dateTime"].replace("Z", "+00:00"))
    elif "date" in end:
        end_time = datetime.strptime(end["date"], "%Y-%m-%d")
    else:
        end_time = start_time

    # Get timezone
    event_timezone = start.get("timeZone") or event.get("timeZone")

    # Title and description
    title = event.get("summary", "Untitled Event")
    description = event.get("description")
    location = event.get("location")

    # Recurrence (note: with singleEvents=True, we get expanded instances)
    recurrence_rule = None
    if event.get("recurrence"):
        for rule in event["recurrence"]:
            if rule.startswith("RRULE:"):
                recurrence_rule = rule[6:]
                break

    recurrence_id = event.get("recurringEventId")

    # Last modified
    updated = event.get("updated")
    if updated:
        last_modified = datetime.fromisoformat(updated.replace("Z", "+00:00"))
    else:
        last_modified = datetime.now(timezone.utc)

    # Store raw event as JSON
    raw_ical = json.dumps(event)

    # Compute checksum
    checksum_data = f"{title}|{description}|{location}|{start_time}|{end_time}|{recurrence_rule}"
    checksum = hashlib.sha256(checksum_data.encode()).hexdigest()

    return {
        "uid": uid,
        "calendar_id": calendar_id,
        "title": title,
        "description": description,
        "location": location,
        "start_time": start_time,
        "end_time": end_time,
        "all_day": all_day,
        "timezone": event_timezone,
        "recurrence_rule": recurrence_rule,
        "recurrence_id": recurrence_id,
        "raw_ical": raw_ical,
        "checksum": checksum,
        "last_modified": last_modified,
    }


def refresh_credentials_if_needed(credentials_data: dict) -> tuple[dict, bool]:
    """
    Refresh credentials if expired.

    Args:
        credentials_data: Stored credentials dictionary

    Returns:
        Tuple of (updated_credentials_data, was_refreshed)
    """
    credentials = get_credentials_from_data(credentials_data)

    if credentials.expired and credentials.refresh_token:
        from google.auth.transport.requests import Request
        credentials.refresh(Request())

        # Return updated credentials data
        updated = {
            "token": credentials.token,
            "refresh_token": credentials.refresh_token,
            "token_uri": credentials.token_uri,
            "client_id": credentials.client_id,
            "client_secret": credentials.client_secret,
            "scopes": list(credentials.scopes),
            "expiry": credentials.expiry.isoformat() if credentials.expiry else None,
        }
        return updated, True

    return credentials_data, False


def import_events_to_google(
    credentials_data: dict,
    calendar_id: str,
    events: list[dict],
) -> tuple[int, int]:
    """
    Write ICS-parsed events to a Google Calendar.

    Args:
        credentials_data: Stored credentials dictionary
        calendar_id: Google Calendar ID to write events into
        events: List of event dicts from parse_ics_content

    Returns:
        Tuple of (inserted_count, skipped_count)
    """
    credentials = get_credentials_from_data(credentials_data)
    service = get_calendar_service(credentials)

    inserted = 0
    skipped = 0

    for event in events:
        body = {"summary": event["title"]}

        if event.get("description"):
            body["description"] = event["description"]
        if event.get("location"):
            body["location"] = event["location"]
        if event.get("uid"):
            body["iCalUID"] = event["uid"]
        if event.get("recurrence_rule"):
            body["recurrence"] = [f"RRULE:{event['recurrence_rule']}"]

        start_dt = event["start_time"]
        end_dt = event["end_time"]

        if event.get("all_day"):
            body["start"] = {"date": start_dt.strftime("%Y-%m-%d")}
            body["end"] = {"date": end_dt.strftime("%Y-%m-%d")}
        else:
            tz_str = event.get("timezone") or "UTC"
            body["start"] = {"dateTime": start_dt.isoformat(), "timeZone": tz_str}
            body["end"] = {"dateTime": end_dt.isoformat(), "timeZone": tz_str}

        try:
            service.events().import_(calendarId=calendar_id, body=body).execute()
            inserted += 1
        except Exception:
            try:
                service.events().insert(calendarId=calendar_id, body=body).execute()
                inserted += 1
            except Exception as e:
                skipped += 1
                last_error = str(e)

    if skipped > 0 and inserted == 0:
        raise RuntimeError(f"All events failed to import. Last error: {last_error}")

    return inserted, skipped
