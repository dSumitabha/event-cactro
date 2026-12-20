"""Request & response validation schemas for Booking Management."""

from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field

from app.modules.notifications.schemas import NotificationResult


class BookingStatus(str, Enum):
    confirmed = "confirmed"
    cancelled = "cancelled"


class BookingCreateRequest(BaseModel):
    event_id: str = Field(..., min_length=1, examples=["67651f0a12ab34cd56ef7890"])
    seats: int = Field(..., ge=1, examples=[2])


class BookingResponse(BaseModel):
    id: str
    user_id: str
    user_name: str
    user_email: str
    event_id: str
    event_title: str
    event_date: datetime
    location: str | None = None
    seats: int
    unit_price: float
    total_amount: float
    status: BookingStatus
    cancelled_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    notification: NotificationResult | None = None
