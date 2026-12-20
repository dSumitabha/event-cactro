"""Notification metadata schema returned inside booking/event responses."""

from typing import Literal
from pydantic import BaseModel


class NotificationResult(BaseModel):
    status: Literal["queued", "mocked", "skipped"]
    recipients: int
    detail: str
