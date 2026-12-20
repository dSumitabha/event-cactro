"""Auth middleware / FastAPI dependencies (like protect & requireRole in Express)."""

from typing import Callable
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pymongo.database import Database

from app.core.database import get_db
from app.core.security import decode_access_token
from app.modules.auth.schemas import UserRole
from app.modules.auth.service import get_user_by_id, serialize_user

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Database = Depends(get_db),
) -> dict:
    """Validate Bearer JWT token and return the logged-in user profile."""
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing authentication token.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized

    payload = decode_access_token(credentials.credentials)
    if not payload or "sub" not in payload:
        raise unauthorized

    user_doc = get_user_by_id(db, payload["sub"])
    if not user_doc:
        raise unauthorized

    return serialize_user(user_doc)


def require_roles(*allowed_roles: UserRole) -> Callable:
    """Reusable role guard for future modules (e.g. Depends(require_roles(UserRole.event_manager)))."""
    allowed_values = {role.value for role in allowed_roles}

    def role_checker(current_user: dict = Depends(get_current_user)) -> dict:
        if current_user["role"] not in allowed_values:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return current_user

    return role_checker
