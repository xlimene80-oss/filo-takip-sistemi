import asyncio
import os
import smtplib
from email.message import EmailMessage
from typing import Optional


def is_smtp_configured() -> bool:
    return bool(os.getenv("SMTP_HOST", "").strip())


def send_alert_email_sync(
    subject: str,
    body: str,
    recipient_override: Optional[str] = None,
) -> bool:
    """
    Sends an alert email via SMTP when SMTP_HOST and a target email are configured.
    Silently no-ops (returns False) if SMTP is not configured so the app never fails.
    """
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    recipient = (recipient_override or os.getenv("ALERT_EMAIL_TO", "")).strip()
    if not smtp_host or not recipient:
        return False

    try:
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError:
        smtp_port = 587

    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").strip()
    sender = smtp_user or "noreply@filotakip.local"

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(body)

    try:
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=10) as server:
                if smtp_user and smtp_pass:
                    server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
                server.ehlo()
                try:
                    server.starttls()
                    server.ehlo()
                except smtplib.SMTPException:
                    pass
                if smtp_user and smtp_pass:
                    server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        return True
    except Exception as exc:
        print(f"SMTP alert email skipped/failed safely: {exc}")
        return False


def schedule_alert_email(
    subject: str,
    body: str,
    recipient_override: Optional[str] = None,
) -> None:
    """Schedules non-blocking background email dispatch if SMTP is configured."""
    if not is_smtp_configured():
        return
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(asyncio.to_thread(send_alert_email_sync, subject, body, recipient_override))
    except RuntimeError:
        # No active event loop (e.g., synchronous unit test)
        send_alert_email_sync(subject, body, recipient_override)
