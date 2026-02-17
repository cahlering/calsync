"""Pydantic schemas for API requests and responses."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from app.models.calendar import SourceType
from app.models.conflict import ConflictType, ConflictStatus


# Calendar schemas
class CalendarBase(BaseModel):
    name: str
    source_type: SourceType
    color: Optional[str] = None
    enabled: bool = True


class CalendarCreate(CalendarBase):
    pass


class CalendarResponse(CalendarBase):
    id: int
    last_synced: Optional[datetime] = None
    created_at: datetime
    event_count: int = 0

    class Config:
        from_attributes = True


class CalendarListResponse(BaseModel):
    calendars: list[CalendarResponse]
    total: int


# Event schemas
class EventBase(BaseModel):
    title: str
    description: Optional[str] = None
    location: Optional[str] = None
    start_time: datetime
    end_time: datetime
    all_day: bool = False


class EventResponse(EventBase):
    id: int
    uid: str
    calendar_id: int
    timezone: Optional[str] = None
    recurrence_rule: Optional[str] = None
    last_modified: datetime
    created_at: datetime

    class Config:
        from_attributes = True


class EventListResponse(BaseModel):
    events: list[EventResponse]
    total: int


# Conflict schemas
class ConflictResponse(BaseModel):
    id: int
    event_a: EventResponse
    event_b: EventResponse
    conflict_type: ConflictType
    status: ConflictStatus
    differences: Optional[str] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ConflictResolveRequest(BaseModel):
    resolution: ConflictStatus
    notes: Optional[str] = None


# Upload response
class ICSUploadResponse(BaseModel):
    calendar_id: int
    calendar_name: str
    events_imported: int
    message: str
