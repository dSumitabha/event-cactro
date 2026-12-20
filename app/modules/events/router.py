"""Event Management routes (Organizer module)."""

from fastapi import APIRouter, BackgroundTasks, Depends, status
from pymongo.database import Database

from app.core.database import get_db
from app.modules.auth.dependencies import require_roles
from app.modules.auth.schemas import UserRole
from app.modules.events.schemas import (
    EventCreateRequest,
    EventDeleteResponse,
    EventResponse,
    EventUpdateRequest,
)
from app.modules.events.service import (
    create_event,
    delete_organizer_event,
    get_confirmed_booking_recipients,
    get_organizer_event,
    list_organizer_events,
    update_organizer_event,
)
from app.modules.notifications.service import (
    build_notification_result,
    send_event_update_notifications,
)

router = APIRouter(prefix="/api/events", tags=["Events (Organizer)"])

# Only logged-in Event Managers can manage events
manager_only = require_roles(UserRole.event_manager)


@router.post("", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
def create_event_route(
    payload: EventCreateRequest,
    db: Database = Depends(get_db),
    current_user: dict = Depends(manager_only),
):
    """Create a new event (seat count, event date, and last booking date are required)."""
    return create_event(db, payload, current_user)


@router.get("", response_model=list[EventResponse], status_code=status.HTTP_200_OK)
def list_events_route(
    db: Database = Depends(get_db),
    current_user: dict = Depends(manager_only),
):
    """List all events belonging to the logged-in Event Manager."""
    return list_organizer_events(db, current_user["id"])


@router.get("/{event_id}", response_model=EventResponse, status_code=status.HTTP_200_OK)
def get_event_route(
    event_id: str,
    db: Database = Depends(get_db),
    current_user: dict = Depends(manager_only),
):
    """Get details of a single event owned by the logged-in Event Manager."""
    return get_organizer_event(db, event_id, current_user["id"])


@router.patch("/{event_id}", response_model=EventResponse, status_code=status.HTTP_200_OK)
def update_event_route(
    event_id: str,
    payload: EventUpdateRequest,
    background_tasks: BackgroundTasks,
    db: Database = Depends(get_db),
    current_user: dict = Depends(manager_only),
):
    """Update an existing event and notify all customers with confirmed bookings."""
    updated_event, changed_fields = update_organizer_event(
        db, event_id, payload, current_user["id"]
    )

    if not changed_fields:
        updated_event["notification"] = build_notification_result(0, "No fields changed.")
        return updated_event

    recipients = get_confirmed_booking_recipients(db, updated_event["id"])
    if recipients:
        background_tasks.add_task(
            send_event_update_notifications,
            updated_event,
            recipients,
            changed_fields,
        )
    updated_event["notification"] = build_notification_result(
        len(recipients),
        "No confirmed bookings to notify.",
    )
    return updated_event


@router.delete("/{event_id}", response_model=EventDeleteResponse, status_code=status.HTTP_200_OK)
def delete_event_route(
    event_id: str,
    db: Database = Depends(get_db),
    current_user: dict = Depends(manager_only),
):
    """Delete an event owned by the logged-in Event Manager."""
    return delete_organizer_event(db, event_id, current_user["id"])
