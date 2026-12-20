"""SendGrid SMTP email helper (internal service — no heavy job queue needed).

Uses Python's built-in smtplib + EmailMessage with FastAPI BackgroundTasks.
When SMTP_PASSWORD (SendGrid API key) is not configured, emails are logged
instead of sent so local development and API reviews keep working smoothly.
"""

from email.message import EmailMessage
from html import escape
import logging
import smtplib

from app.core.config import (
    SMTP_FROM_EMAIL,
    SMTP_FROM_NAME,
    SMTP_HOST,
    SMTP_PASSWORD,
    SMTP_PORT,
    SMTP_USERNAME,
    SMTP_USE_TLS,
)

logger = logging.getLogger(__name__)


def is_smtp_configured() -> bool:
    """Return True when real SendGrid SMTP credentials are present in .env."""
    if not SMTP_PASSWORD:
        return False
    return "your-sendgrid-api-key" not in SMTP_PASSWORD.lower()


def build_notification_result(recipient_count: int, reason_if_empty: str) -> dict:
    """Describe how notifications will be handled for the API response."""
    if recipient_count <= 0:
        return {
            "status": "skipped",
            "recipients": 0,
            "detail": reason_if_empty,
        }
    if not is_smtp_configured():
        return {
            "status": "mocked",
            "recipients": recipient_count,
            "detail": "SMTP credentials not configured; notification logged instead of emailed.",
        }
    return {
        "status": "queued",
        "recipients": recipient_count,
        "detail": f"Email notification queued via {SMTP_HOST}.",
    }


def send_email(to_email: str, subject: str, text_body: str, html_body: str | None = None) -> dict:
    """Send a single email via SendGrid SMTP, or mock/log cleanly if unconfigured."""
    if not to_email:
        return {"sent": False, "mode": "skipped", "reason": "Missing recipient email"}

    if not is_smtp_configured():
        logger.info(
            "[EMAIL MOCKED - SMTP not configured] to=%s | subject=%s | body=%s",
            to_email,
            subject,
            text_body.replace("\n", " "),
        )
        return {"sent": False, "mode": "mocked", "reason": "SMTP credentials not configured"}

    msg = EmailMessage()
    msg["From"] = f"{SMTP_FROM_NAME} <{SMTP_FROM_EMAIL}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
            server.ehlo()
            if SMTP_USE_TLS:
                server.starttls()
                server.ehlo()
            server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.send_message(msg)
        logger.info("[EMAIL SENT] to=%s | subject=%s", to_email, subject)
        return {"sent": True, "mode": "smtp", "to": to_email}
    except (smtplib.SMTPException, OSError) as exc:
        logger.warning("[EMAIL FAILED] to=%s | subject=%s | error=%s", to_email, subject, exc)
        return {"sent": False, "mode": "error", "reason": str(exc)}


def send_booking_confirmation(
    booking: dict,
    organizer_email: str | None = None,
    organizer_name: str | None = None,
) -> list[dict]:
    """Notify both the customer and the event manager after a successful booking."""
    event_title = booking["event_title"]
    event_date = booking["event_date"]
    location = booking.get("location") or "TBA"
    seats = booking["seats"]
    total_amount = booking["total_amount"]
    booking_id = booking["id"]
    customer_name = booking["user_name"]
    customer_email = booking["user_email"]

    results: list[dict] = []

    # 1. Customer confirmation email
    customer_subject = f"Booking Confirmed: {event_title}"
    customer_text = (
        f"Hi {customer_name},\n\n"
        f"Your booking is confirmed!\n"
        f"Booking ID: {booking_id}\n"
        f"Event: {event_title}\n"
        f"Date: {event_date}\n"
        f"Location: {location}\n"
        f"Seats: {seats}\n"
        f"Total Amount: {total_amount}\n\n"
        f"Thank you for booking with event-cactro."
    )
    customer_html = (
        f"<p>Hi {escape(customer_name)},</p>"
        f"<p>Your booking is <strong>confirmed</strong>!</p>"
        f"<ul>"
        f"<li><strong>Booking ID:</strong> {escape(booking_id)}</li>"
        f"<li><strong>Event:</strong> {escape(event_title)}</li>"
        f"<li><strong>Date:</strong> {escape(str(event_date))}</li>"
        f"<li><strong>Location:</strong> {escape(location)}</li>"
        f"<li><strong>Seats:</strong> {seats}</li>"
        f"<li><strong>Total Amount:</strong> {total_amount}</li>"
        f"</ul>"
        f"<p>Thank you for booking with event-cactro.</p>"
    )
    results.append(send_email(customer_email, customer_subject, customer_text, customer_html))

    # 2. Event Manager notification email
    if organizer_email:
        mgr_name = organizer_name or "Event Manager"
        mgr_subject = f"New Booking for {event_title}"
        mgr_text = (
            f"Hi {mgr_name},\n\n"
            f"A customer just booked your event.\n"
            f"Booking ID: {booking_id}\n"
            f"Event: {event_title}\n"
            f"Customer: {customer_name} ({customer_email})\n"
            f"Seats Booked: {seats}\n"
            f"Total Amount: {total_amount}\n"
        )
        mgr_html = (
            f"<p>Hi {escape(mgr_name)},</p>"
            f"<p>A customer just booked your event <strong>{escape(event_title)}</strong>.</p>"
            f"<ul>"
            f"<li><strong>Booking ID:</strong> {escape(booking_id)}</li>"
            f"<li><strong>Customer:</strong> {escape(customer_name)} ({escape(customer_email)})</li>"
            f"<li><strong>Seats Booked:</strong> {seats}</li>"
            f"<li><strong>Total Amount:</strong> {total_amount}</li>"
            f"</ul>"
        )
        results.append(send_email(organizer_email, mgr_subject, mgr_text, mgr_html))

    return results


def send_event_update_notifications(
    event: dict,
    recipients: list[dict],
    changed_fields: list[str],
) -> list[dict]:
    """Notify all customers with confirmed bookings when an event is updated."""
    event_title = event["title"]
    event_date = event["event_date"]
    location = event.get("location") or "TBA"
    changes_summary = ", ".join(changed_fields) if changed_fields else "event details"

    results: list[dict] = []
    subject = f"Event Updated: {event_title}"

    for recipient in recipients:
        name = recipient.get("name") or "Customer"
        email = recipient["email"]
        text_body = (
            f"Hi {name},\n\n"
            f"An event you booked has been updated.\n"
            f"Event: {event_title}\n"
            f"Updated Fields: {changes_summary}\n"
            f"Event Date: {event_date}\n"
            f"Location: {location}\n\n"
            f"Please review the latest details before attending."
        )
        html_body = (
            f"<p>Hi {escape(name)},</p>"
            f"<p>An event you booked has been <strong>updated</strong>.</p>"
            f"<ul>"
            f"<li><strong>Event:</strong> {escape(event_title)}</li>"
            f"<li><strong>Updated Fields:</strong> {escape(changes_summary)}</li>"
            f"<li><strong>Event Date:</strong> {escape(str(event_date))}</li>"
            f"<li><strong>Location:</strong> {escape(location)}</li>"
            f"</ul>"
            f"<p>Please review the latest details before attending.</p>"
        )
        results.append(send_email(email, subject, text_body, html_body))

    return results
