import asyncio
import logging
import os
import smtplib
import threading
import time
from email.message import EmailMessage
from typing import Any, Dict, Optional, Tuple
from weakref import WeakKeyDictionary

logger = logging.getLogger(__name__)

MAX_CONCURRENT_EMAIL_TASKS = max(1, int(os.getenv("MAX_CONCURRENT_EMAIL_TASKS", "5")))
MAX_PENDING_EMAIL_TASKS = max(
    MAX_CONCURRENT_EMAIL_TASKS,
    int(os.getenv("MAX_PENDING_EMAIL_TASKS", "50")),
)
EMAIL_RATE_LIMIT_SECONDS = max(1.0, float(os.getenv("EMAIL_RATE_LIMIT_SECONDS", "60.0")))

_loop_semaphores: "WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = WeakKeyDictionary()
_active_email_tasks: "set[asyncio.Task]" = set()

_email_rate_lock = threading.Lock()
_email_last_sent_mono: Dict[Tuple[Any, str], float] = {}


def reset_email_rate_limits() -> None:
    """Clears in-memory email rate-limit history (primarily for tests)."""
    with _email_rate_lock:
        _email_last_sent_mono.clear()


def _allow_email_rate(
    vehicle_id: Optional[int],
    alert_type: Optional[str],
    rate_limit_seconds: Optional[float] = None,
) -> bool:
    """Enforces max 1 email per (vehicle_id, alert_type) within EMAIL_RATE_LIMIT_SECONDS (default 60s)."""
    if vehicle_id is None or not alert_type:
        return True
    window = EMAIL_RATE_LIMIT_SECONDS if rate_limit_seconds is None else float(rate_limit_seconds)
    if window <= 0:
        return True

    key = (vehicle_id, alert_type.upper())
    now_mono = time.monotonic()
    with _email_rate_lock:
        # Opportunistically prune stale entries to keep memory bounded
        if len(_email_last_sent_mono) > 1000:
            stale_keys = [k for k, ts in _email_last_sent_mono.items() if (now_mono - ts) >= window * 2]
            for k in stale_keys:
                _email_last_sent_mono.pop(k, None)

        last_sent = _email_last_sent_mono.get(key)
        if last_sent is not None and (now_mono - last_sent) < window:
            return False
        _email_last_sent_mono[key] = now_mono
        return True


def _get_loop_semaphore(loop: asyncio.AbstractEventLoop) -> asyncio.Semaphore:
    sem = _loop_semaphores.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(MAX_CONCURRENT_EMAIL_TASKS)
        _loop_semaphores[loop] = sem
    return sem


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
        logger.warning("SMTP alert email skipped/failed safely: %s", exc)
        return False


async def _bounded_send_email(
    sem: asyncio.Semaphore,
    subject: str,
    body: str,
    recipient_override: Optional[str] = None,
) -> bool:
    async with sem:
        return await asyncio.to_thread(send_alert_email_sync, subject, body, recipient_override)


def schedule_alert_email(
    subject: str,
    body: str,
    recipient_override: Optional[str] = None,
    *,
    vehicle_id: Optional[int] = None,
    alert_type: Optional[str] = None,
    rate_limit_seconds: Optional[float] = None,
) -> bool:
    """
    Schedules non-blocking background email dispatch if SMTP is configured,
    enforcing:
    - Per-(vehicle_id, alert_type) rate limit (default max 1 email / 60s)
    - Bounded pending queue (MAX_PENDING_EMAIL_TASKS)
    - Bounded concurrent SMTP dispatches (MAX_CONCURRENT_EMAIL_TASKS)
    """
    if not is_smtp_configured():
        return False

    if not _allow_email_rate(vehicle_id, alert_type, rate_limit_seconds=rate_limit_seconds):
        logger.info(
            "SMTP alert email rate-limited for vehicle_id=%s alert_type=%s.",
            vehicle_id,
            alert_type,
        )
        return False

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # No active event loop (e.g., synchronous unit test)
        return send_alert_email_sync(subject, body, recipient_override)

    # Prune completed tasks before enforcing pending cap
    for done_task in [t for t in _active_email_tasks if t.done()]:
        _active_email_tasks.discard(done_task)

    if len(_active_email_tasks) >= MAX_PENDING_EMAIL_TASKS:
        logger.warning(
            "SMTP alert email dropped: pending task limit reached (%d).",
            MAX_PENDING_EMAIL_TASKS,
        )
        return False

    sem = _get_loop_semaphore(loop)
    task = loop.create_task(_bounded_send_email(sem, subject, body, recipient_override))
    _active_email_tasks.add(task)
    task.add_done_callback(_active_email_tasks.discard)
    return True
