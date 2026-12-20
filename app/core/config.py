"""App configuration loaded from .env (like process.env in Node/MERN)."""

import os
from dotenv import load_dotenv

load_dotenv()

MONGO_URL: str = os.getenv("MONGO_URL", "").strip()
DB_NAME: str = os.getenv("DB_NAME", "event_cactro").strip()

JWT_SECRET: str = os.getenv("JWT_SECRET", "dev-only-change-me").strip()
JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256").strip()
JWT_EXPIRE_MINUTES: int = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))

# SendGrid SMTP settings (optional in dev; emails are safely mocked if SMTP_PASSWORD is unset)
SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.sendgrid.net").strip()
SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
SMTP_USERNAME: str = os.getenv("SMTP_USERNAME", "apikey").strip()
SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "").strip()
SMTP_FROM_EMAIL: str = os.getenv("SMTP_FROM_EMAIL", "noreply@event-cactro.local").strip()
SMTP_FROM_NAME: str = os.getenv("SMTP_FROM_NAME", "event-cactro").strip()
SMTP_USE_TLS: bool = os.getenv("SMTP_USE_TLS", "true").strip().lower() in ("1", "true", "yes")
