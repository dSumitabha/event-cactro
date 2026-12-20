"""Booking Management routes (Customer module)."""

from fastapi import APIRouter, BackgroundTasks, Depends, status
from pymongo.database import Database

from app.core.database import get_db
from app.modules.auth.dependencies import require_roles
from app.modules.auth.schemas import UserRole
from app.modules.bookings.schemas import BookingCreateRequest, BookingResponse
from app.modules.bookings.service import (
    cancel_user_booking,
    create_booking,
    get_organizer_contact,
    get_user_booking,
    list_user_bookings,
)
from app.modules.notifications.service import (
    build_notification_result,
    send_booking_confirmation,
)

router = APIRouter(prefix="/api/bookings", tags=["Bookings (Customer)"])

# Only logged-in customers (role: user) can manage their bookings
customer_only = require_roles(UserRole.user)


@router.post("", response_model=BookingResponse, status_code=status.HTTP_201_CREATED)
def create_booking_route(
    payload: BookingCreateRequest,
    background_tasks: BackgroundTasks,
    db: Database = Depends(get_db),
    current_user: dict = Depends(customer_only),
):
    """Book one or more seats for an event and notify both customer and organizer."""
    booking = create_booking(db, payload, current_user)
    organizer = get_organizer_contact(db, booking["event_id"])
    organizer_email = organizer["email"] if organizer else None
    organizer_name = organizer["name"] if organizer else None

    recipient_count = 1 + (1 if organizer_email else 0)
    background_tasks.add_task(
        send_booking_confirmation,
        booking,
        organizer_email,
        organizer_name,
    )
    booking["notification"] = build_notification_result(
        recipient_count,
        "No recipient emails available.",
    )
    return booking


@router.get("", response_model=list[BookingResponse], status_code=status.HTTP_200_OK)
def list_bookings_route(
    db: Database = Depends(get_db),
    current_user: dict = Depends(customer_only),
):
    """List all bookings belonging to the logged-in customer."""
    return list_user_bookings(db, current_user["id"])


@router.get("/{booking_id}", response_model=BookingResponse, status_code=status.HTTP_200_OK)
def get_booking_route(
    booking_id: str,
    db: Database = Depends(get_db),
    current_user: dict = Depends(customer_only),
):
    """Get details of a single booking owned by the logged-in customer."""
    return get_user_booking(db, booking_id, current_user["id"])


@router.patch(
    "/{booking_id}/cancel",
    response_model=BookingResponse,
    status_code=status.HTTP_200_OK,
)
def cancel_booking_route(
    booking_id: str,
    db: Database = Depends(get_db),
    current_user: dict = Depends(customer_only),
):
    """Cancel a confirmed booking and restore its seats to the event."""
    return cancel_user_booking(db, booking_id, current_user["id"])
