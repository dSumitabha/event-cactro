"""Business logic & atomic MongoDB operations for Booking Management (Customer)."""

from datetime import datetime, timezone
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status
from pymongo import ReturnDocument
from pymongo.database import Database

from app.modules.bookings.schemas import BookingCreateRequest, BookingStatus
from app.modules.events.schemas import to_utc


def serialize_booking(doc: dict) -> dict:
    """Convert a MongoDB booking document into an API response dict."""
    return {
        "id": str(doc["_id"]),
        "user_id": doc["user_id"],
        "user_name": doc.get("user_name", ""),
        "user_email": doc.get("user_email", ""),
        "event_id": doc["event_id"],
        "event_title": doc.get("event_title", ""),
        "event_date": doc["event_date"],
        "location": doc.get("location"),
        "seats": doc["seats"],
        "unit_price": doc.get("unit_price", 0.0),
        "total_amount": doc.get("total_amount", 0.0),
        "status": doc["status"],
        "cancelled_at": doc.get("cancelled_at"),
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
    }


def _parse_object_id(value: str, detail: str) -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def _get_owned_booking_doc(db: Database, booking_id: str, user_id: str) -> dict:
    """Fetch a booking by ObjectId and verify it belongs to the logged-in customer."""
    object_id = _parse_object_id(booking_id, "Booking not found.")
    doc = db["bookings"].find_one({"_id": object_id})
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Booking not found.",
        )
    if doc["user_id"] != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this booking.",
        )
    return doc


def create_booking(db: Database, payload: BookingCreateRequest, current_user: dict) -> dict:
    """Atomically reserve seats on an event and create a confirmed booking."""
    event_oid = _parse_object_id(payload.event_id, "Event not found.")
    now = datetime.now(timezone.utc)

    event_doc = db["events"].find_one({"_id": event_oid})
    if not event_doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event not found.",
        )

    if now > to_utc(event_doc["last_booking_date"]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Booking deadline has passed for this event.",
        )

    # Atomic seat reservation prevents overselling under concurrent requests
    updated_event = db["events"].find_one_and_update(
        {
            "_id": event_oid,
            "available_seats": {"$gte": payload.seats},
        },
        {
            "$inc": {"available_seats": -payload.seats},
            "$set": {"updated_at": now},
        },
        return_document=ReturnDocument.AFTER,
    )
    if not updated_event:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Not enough available seats for this event.",
        )

    unit_price = float(updated_event.get("price", 0.0))
    booking_doc = {
        "user_id": current_user["id"],
        "user_name": current_user["name"],
        "user_email": current_user["email"],
        "event_id": str(updated_event["_id"]),
        "event_title": updated_event["title"],
        "event_date": updated_event["event_date"],
        "location": updated_event.get("location"),
        "seats": payload.seats,
        "unit_price": unit_price,
        "total_amount": round(unit_price * payload.seats, 2),
        "status": BookingStatus.confirmed.value,
        "cancelled_at": None,
        "created_at": now,
        "updated_at": now,
    }

    try:
        result = db["bookings"].insert_one(booking_doc)
    except Exception:
        # Roll back reserved seats if booking insert fails
        db["events"].update_one(
            {"_id": event_oid},
            {"$inc": {"available_seats": payload.seats}, "$set": {"updated_at": now}},
        )
        raise

    booking_doc["_id"] = result.inserted_id
    return serialize_booking(booking_doc)


def get_organizer_contact(db: Database, event_id: str) -> dict | None:
    """Look up the organizer's email and name for booking notification emails."""
    event_oid = _parse_object_id(event_id, "Event not found.")
    event_doc = db["events"].find_one({"_id": event_oid}, {"organizer_id": 1, "organizer_name": 1})
    if not event_doc:
        return None
    try:
        organizer_oid = ObjectId(event_doc["organizer_id"])
    except (InvalidId, TypeError):
        return None
    organizer = db["users"].find_one({"_id": organizer_oid}, {"email": 1, "name": 1})
    if not organizer or not organizer.get("email"):
        return None
    return {"email": organizer["email"], "name": organizer.get("name") or event_doc.get("organizer_name")}


def list_user_bookings(db: Database, user_id: str) -> list[dict]:
    """List all bookings belonging to the logged-in customer (newest first)."""
    cursor = db["bookings"].find({"user_id": user_id}).sort("created_at", -1)
    return [serialize_booking(doc) for doc in cursor]


def get_user_booking(db: Database, booking_id: str, user_id: str) -> dict:
    """Get a single booking owned by the logged-in customer."""
    doc = _get_owned_booking_doc(db, booking_id, user_id)
    return serialize_booking(doc)


def cancel_user_booking(db: Database, booking_id: str, user_id: str) -> dict:
    """Atomically cancel a confirmed booking and restore reserved seats to the event."""
    existing = _get_owned_booking_doc(db, booking_id, user_id)
    if existing["status"] == BookingStatus.cancelled.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Booking is already cancelled.",
        )

    now = datetime.now(timezone.utc)
    # Atomic status flip ensures concurrent cancel requests cannot double-restore seats
    cancelled_doc = db["bookings"].find_one_and_update(
        {
            "_id": existing["_id"],
            "user_id": user_id,
            "status": BookingStatus.confirmed.value,
        },
        {
            "$set": {
                "status": BookingStatus.cancelled.value,
                "cancelled_at": now,
                "updated_at": now,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if not cancelled_doc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Booking is already cancelled.",
        )

    # Restore seats if the event still exists
    try:
        event_oid = ObjectId(existing["event_id"])
    except (InvalidId, TypeError):
        event_oid = None

    if event_oid is not None:
        db["events"].update_one(
            {"_id": event_oid},
            {"$inc": {"available_seats": existing["seats"]}, "$set": {"updated_at": now}},
        )

    return serialize_booking(cancelled_doc)
