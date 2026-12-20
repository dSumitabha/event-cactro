"""MongoDB connection helper (like config/db.js in MERN)."""

import logging
from fastapi import HTTPException, status
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import PyMongoError

from app.core.config import DB_NAME, MONGO_URL

logger = logging.getLogger(__name__)

_client: MongoClient | None = None
_indexes_ready: bool = False


def _is_mongo_url_configured() -> bool:
    if not MONGO_URL:
        return False
    # Treat untouched template placeholder as unconfigured
    return "<username>" not in MONGO_URL and "<password>" not in MONGO_URL


def get_client() -> MongoClient | None:
    """Create or reuse the MongoClient singleton."""
    global _client
    if not _is_mongo_url_configured():
        return None
    if _client is None:
        _client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=5000)
    return _client


def ensure_indexes(db: Database) -> None:
    """Ensure required indexes exist (safe to call once)."""
    global _indexes_ready
    if _indexes_ready:
        return
    db["users"].create_index("email", unique=True)
    db["events"].create_index("organizer_id")
    db["events"].create_index("event_date")
    db["bookings"].create_index("user_id")
    db["bookings"].create_index("event_id")
    _indexes_ready = True


def init_db() -> None:
    """Check MongoDB on app startup without blocking Swagger docs if .env isn't ready yet."""
    client = get_client()
    if client is None:
        logger.warning(
            "MONGO_URL is not configured in .env yet. "
            "Server will start, but database endpoints will return 503 until configured."
        )
        return
    try:
        client.admin.command("ping")
        ensure_indexes(client[DB_NAME])
        logger.info("Connected to MongoDB database '%s'", DB_NAME)
    except PyMongoError as exc:
        logger.warning("Could not connect to MongoDB on startup: %s", exc)


def close_db() -> None:
    """Close MongoDB connection cleanly on shutdown."""
    global _client, _indexes_ready
    if _client is not None:
        _client.close()
        _client = None
        _indexes_ready = False


def get_db() -> Database:
    """FastAPI dependency returning the MongoDB database instance."""
    client = get_client()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MONGO_URL is not configured in .env yet. Add your MongoDB URL and restart the server.",
        )
    db = client[DB_NAME]
    try:
        ensure_indexes(db)
    except PyMongoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database connection error: {exc}",
        )
    return db
