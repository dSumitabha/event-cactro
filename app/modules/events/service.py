"""Business logic & MongoDB queries for Event Management (Organizer)."""

from datetime import datetime, timezone
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status
from pymongo.database import Database

from app.modules.events.schemas import EventCreateRequest, EventUpdateRequest, to_utc


def serialize_event(doc: dict) -> dict:
    """Convert a MongoDB event document into an API response dict."""
    return {
        "id": str(doc["_id"]),
        "title": doc["title"],
        "description": doc.get("description"),
        "location": doc.get("location"),
        "category": doc.get("category"),
        "price": doc.get("price", 0.0),
        "total_seats": doc["total_seats"],
        "available_seats": doc["available_seats"],
        "event_date": doc["event_date"],
        "last_booking_date": doc["last_booking_date"],
        "organizer_id": doc["organizer_id"],
        "organizer_name": doc.get("organizer_name", ""),
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
    }


def _get_owned_event_doc(db: Database, event_id: str, organizer_id: str) -> dict:
    """Fetch an event by ObjectId and verify it belongs to the logged-in Event Manager."""
    try:
        object_id = ObjectId(event_id)
    except (InvalidId, TypeError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found.",
        )

    doc = db["events"].find_one({"_id": object_id})
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found.",
        )

    if doc["organizer_id"] != organizer_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this event.",
        )

    return doc


def create_event(db: Database, payload: EventCreateRequest, current_user: dict) -> dict:
    """Create a new event owned by the logged-in Event Manager."""
    now = datetime.now(timezone.utc)
    event_doc = {
        "title": payload.title.strip(),
        "description": payload.description.strip() if payload.description else None,
        "location": payload.location.strip() if payload.location else None,
        "category": payload.category.strip() if payload.category else None,
        "price": payload.price,
        "total_seats": payload.total_seats,
        "available_seats": payload.total_seats,
        "event_date": to_utc(payload.event_date),
        "last_booking_date": to_utc(payload.last_booking_date),
        "organizer_id": current_user["id"],
        "organizer_name": current_user["name"],
        "created_at": now,
        "updated_at": now,
    }

    result = db["events"].insert_one(event_doc)
    event_doc["_id"] = result.inserted_id
    return serialize_event(event_doc)


def list_organizer_events(db: Database, organizer_id: str) -> list[dict]:
    """List all events created by the logged-in Event Manager."""
    cursor = db["events"].find({"organizer_id": organizer_id}).sort("event_date", 1)
    return [serialize_event(doc) for doc in cursor]


def get_organizer_event(db: Database, event_id: str, organizer_id: str) -> dict:
    """Get a single event owned by the logged-in Event Manager."""
    doc = _get_owned_event_doc(db, event_id, organizer_id)
    return serialize_event(doc)


def update_organizer_event(
    db: Database,
    event_id: str,
    payload: EventUpdateRequest,
    organizer_id: str,
) -> tuple[dict, list[str]]:
    """Partially update an event owned by the logged-in Event Manager.

    Returns (serialized_event, changed_field_names).
    """
    existing = _get_owned_event_doc(db, event_id, organizer_id)
    updates = payload.model_dump(exclude_unset=True)

    if not updates:
        return serialize_event(existing), []

    # Strip text fields when provided
    for field in ("title", "description", "location", "category"):
        if field in updates and updates[field] is not None:
            updates[field] = updates[field].strip()

    # Validate merged event_date & last_booking_date
    merged_event_date = to_utc(updates.get("event_date") or existing["event_date"])
    merged_last_booking_date = to_utc(
        updates.get("last_booking_date") or existing["last_booking_date"]
    )
    if merged_last_booking_date > merged_event_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="last_booking_date must be on or before event_date.",
        )

    if "event_date" in updates:
        updates["event_date"] = merged_event_date
    if "last_booking_date" in updates:
        updates["last_booking_date"] = merged_last_booking_date

    # Keep available_seats consistent when total_seats changes
    if "total_seats" in updates:
        booked_seats = existing["total_seats"] - existing["available_seats"]
        new_total_seats = updates["total_seats"]
        if new_total_seats < booked_seats:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"total_seats cannot be less than already booked seats ({booked_seats}).",
            )
        updates["available_seats"] = new_total_seats - booked_seats

    changed_fields = [key for key in updates.keys() if key != "available_seats"]
    updates["updated_at"] = datetime.now(timezone.utc)

    db["events"].update_one({"_id": existing["_id"]}, {"$set": updates})
    updated_doc = {**existing, **updates}
    return serialize_event(updated_doc), changed_fields


def get_confirmed_booking_recipients(db: Database, event_id: str) -> list[dict]:
    """Return deduplicated customer contacts for all confirmed bookings on an event."""
    cursor = db["bookings"].find(
        {"event_id": event_id, "status": "confirmed"},
        {"user_email": 1, "user_name": 1},
    )
    seen_emails: set[str] = set()
    recipients: list[dict] = []
    for doc in cursor:
        email = (doc.get("user_email") or "").strip().lower()
        if not email or email in seen_emails:
            continue
        seen_emails.add(email)
        recipients.append({"email": email, "name": doc.get("user_name") or "Customer"})
    return recipients


def delete_organizer_event(db: Database, event_id: str, organizer_id: str) -> dict:
    """Delete an event owned by the logged-in Event Manager."""
    existing = _get_owned_event_doc(db, event_id, organizer_id)
    db["events"].delete_one({"_id": existing["_id"]})
    return {"message": "Event deleted successfully.", "id": str(existing["_id"])}
