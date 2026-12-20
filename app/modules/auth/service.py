"""Auth business logic & MongoDB queries (like services/controllers in MERN)."""

from datetime import datetime, timezone
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.core.security import create_access_token, hash_password, verify_password
from app.modules.auth.schemas import LoginRequest, RegisterRequest


def serialize_user(doc: dict) -> dict:
    """Convert a MongoDB user document into a safe API response dict (never exposes password_hash)."""
    return {
        "id": str(doc["_id"]),
        "name": doc["name"],
        "email": doc["email"],
        "role": doc["role"],
        "created_at": doc["created_at"],
    }


def _build_auth_response(user_doc: dict) -> dict:
    user = serialize_user(user_doc)
    token = create_access_token({"sub": user["id"], "role": user["role"]})
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": user,
    }


def register_user(db: Database, payload: RegisterRequest) -> dict:
    """Create a new user in MongoDB and return a signed JWT + user profile."""
    users = db["users"]
    email = payload.email.lower().strip()

    if users.find_one({"email": email}):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user_doc = {
        "name": payload.name.strip(),
        "email": email,
        "password_hash": hash_password(payload.password),
        "role": payload.role.value,
        "created_at": datetime.now(timezone.utc),
    }

    try:
        result = users.insert_one(user_doc)
    except DuplicateKeyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user_doc["_id"] = result.inserted_id
    return _build_auth_response(user_doc)


def login_user(db: Database, payload: LoginRequest) -> dict:
    """Verify email & password and return a signed JWT + user profile."""
    users = db["users"]
    email = payload.email.lower().strip()

    user_doc = users.find_one({"email": email})
    if not user_doc or not verify_password(payload.password, user_doc["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    return _build_auth_response(user_doc)


def get_user_by_id(db: Database, user_id: str) -> dict | None:
    """Fetch a single user document by MongoDB ObjectId string."""
    try:
        object_id = ObjectId(user_id)
    except (InvalidId, TypeError):
        return None
    return db["users"].find_one({"_id": object_id})
