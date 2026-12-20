"""Request & response validation schemas for auth (like Zod/Joi in MERN)."""

from datetime import datetime
from enum import Enum
from pydantic import BaseModel, EmailStr, Field


class UserRole(str, Enum):
    """Allowed user roles in the platform."""

    event_manager = "event_manager"  # Organizer
    user = "user"                    # Customer / attendee


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100, examples=["Saikat Das"])
    email: EmailStr = Field(..., examples=["saikat@example.com"])
    password: str = Field(..., min_length=6, max_length=128, examples=["secret123"])
    role: UserRole = Field(default=UserRole.user, examples=["user"])


class LoginRequest(BaseModel):
    email: EmailStr = Field(..., examples=["saikat@example.com"])
    password: str = Field(..., min_length=1, max_length=128, examples=["secret123"])


class UserResponse(BaseModel):
    id: str
    name: str
    email: EmailStr
    role: UserRole
    created_at: datetime


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse
