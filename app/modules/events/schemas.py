"""Request & response validation schemas for Event Management."""

from datetime import datetime, timezone
from pydantic import BaseModel, Field, model_validator

from app.modules.notifications.schemas import NotificationResult


def to_utc(dt: datetime) -> datetime:
    """Normalize naive or aware datetime to UTC for safe comparisons."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class EventCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=150, examples=["Tech Meetup 2026"])
    description: str | None = Field(
        default=None,
        max_length=2000,
        examples=["Evening networking and lightning talks."],
    )
    location: str | None = Field(
        default=None,
        max_length=200,
        examples=["Bengaluru Auditorium"],
    )
    category: str | None = Field(default=None, max_length=80, examples=["Technology"])
    price: float = Field(default=0.0, ge=0, examples=[499.0])
    total_seats: int = Field(..., ge=1, examples=[100])
    event_date: datetime = Field(..., examples=["2026-12-30T18:00:00Z"])
    last_booking_date: datetime = Field(..., examples=["2026-12-28T23:59:59Z"])

    @model_validator(mode="after")
    def validate_dates(self):
        if to_utc(self.last_booking_date) > to_utc(self.event_date):
            raise ValueError("last_booking_date must be on or before event_date.")
        return self


class EventUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    location: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=80)
    price: float | None = Field(default=None, ge=0)
    total_seats: int | None = Field(default=None, ge=1)
    event_date: datetime | None = None
    last_booking_date: datetime | None = None


class EventResponse(BaseModel):
    id: str
    title: str
    description: str | None = None
    location: str | None = None
    category: str | None = None
    price: float
    total_seats: int
    available_seats: int
    event_date: datetime
    last_booking_date: datetime
    organizer_id: str
    organizer_name: str
    created_at: datetime
    updated_at: datetime
    notification: NotificationResult | None = None


class EventDeleteResponse(BaseModel):
    message: str
    id: str
