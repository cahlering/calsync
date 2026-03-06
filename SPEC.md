# CalSync — Specification & Roadmap

## Overview

CalSync is a self-hosted calendar synchronization web application built with FastAPI. It allows users to connect multiple calendar sources, view and search events in a unified interface, detect scheduling conflicts, and export calendars.

---

## Current State

### Tech Stack
- **Backend:** FastAPI (Python 3.13), SQLAlchemy, SQLite
- **Frontend:** Jinja2 templates, vanilla HTML/CSS/JS
- **Auth:** Google OAuth 2.0 via `google-auth-oauthlib`
- **Parsing:** `icalendar` library for ICS files
- **Scheduling:** Background sync via APScheduler

### Implemented Features

#### Calendar Sources
- **Google Calendar** — OAuth 2.0 connect/disconnect, imports primary and additional calendars, token refresh
- **ICS File Upload** — drag-and-drop or file picker, parses and stores events locally
- **iCal URL Import** — fetches a `webcal://` or `https://` ICS URL and stores events locally (one-time import; not re-syncable yet)
- **Write to Google Calendar** — fetches an iCal URL and writes events directly into a connected Google Calendar

#### Event Management
- Unified event listing with filtering by calendar, date range, and search
- Event detail view
- Per-calendar sync (re-fetch and diff events)
- Bulk sync all calendars

#### Conflict Detection
- Detects overlapping events across calendars
- Conflict resolution UI (mark as resolved, ignored, etc.)

#### Export
- Export any calendar as an ICS file

#### Web UI
- Dashboard with stats and upcoming events
- Calendar management page
- Events list with pagination
- Conflicts resolution page

### API
REST API available under `/api/` prefix:
- `GET/POST /api/calendars` — list and create calendars
- `GET/DELETE /api/calendars/{id}` — get and delete a calendar
- `GET /api/events` — list events with filtering
- `GET/DELETE /api/events/{id}` — get and delete an event
- `POST /api/sync/{calendar_id}` — sync a calendar
- `POST /api/sync/all` — sync all calendars
- `GET /api/export/calendar/{id}` — export calendar as ICS

---

## Known Issues

- **Debug endpoint not removed:** `GET /auth/google/debug` is still live and should be removed before any production deployment.
- **OAuth state is in-memory:** The `oauth_states` dict in `auth.py` is not persisted. Server restarts during an OAuth flow will break it. Noted in code as "use Redis in production".
- **iCal URL import is one-time:** Importing from a webcal URL creates a static snapshot. The Sync button will re-fetch, but there is no scheduled/automatic re-sync for URL-based calendars.
- **Scope change requires manual reconnect:** If OAuth scopes change, users must manually disconnect and reconnect their Google account. There is no automated prompt or migration.
- **No user accounts:** The app is single-user with no authentication layer. All calendars and events are shared by anyone with access to the server.

---

## Planned Improvements

### Near-term

- **Remove debug endpoint** — delete `GET /auth/google/debug` from `auth.py`
- **Automatic scope re-auth prompt** — detect when stored credentials are missing required scopes and redirect the user to re-authorize rather than failing silently
- **iCal URL as a live sync source** — store the URL and re-fetch on sync, diffing against existing events the same way Google Calendar sync does
- **Microsoft Outlook OAuth** — the UI buttons and config stubs exist; implement the OAuth flow and event sync using the Microsoft Graph API
- **Apple Calendar / CalDAV** — implement CalDAV client for iCloud and other CalDAV providers

### Longer-term

- **Multi-user support** — user accounts, per-user calendar isolation, session management
- **Persistent OAuth state** — replace in-memory `oauth_states` dict with Redis or DB-backed storage
- **Two-way Google sync** — write local changes back to Google Calendar, not just read
- **Recurring event expansion** — currently recurring events are stored as-is; consider expanding instances for better conflict detection
- **Conflict auto-resolution rules** — user-defined rules for automatically resolving common conflict types
- **Notifications** — email or webhook alerts when new conflicts are detected or syncs fail
- **Mobile-friendly UI** — current UI is functional but not optimized for small screens
