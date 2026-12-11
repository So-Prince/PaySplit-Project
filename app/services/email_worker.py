"""Transactional outbox consumer for authentication emails.

Runs inside the API process so staging does not need a separately billed
Render background-worker service. PostgreSQL row locking prevents multiple
API instances from claiming the same event.
"""
import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Callable

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.encryption import decrypt_auth_email_token
from app.models.payout import OutboxEvent
from app.services.email_outbox import AUTH_EMAIL_EVENT
from app.services.payout_outbox import (
    claim_outbox_events,
    complete_outbox_event,
    retry_outbox_event,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 20
POLL_INTERVAL_SECONDS = 5
MAX_ATTEMPTS = 8


def email_delivery_configured(config=settings) -> bool:
    """Require a complete authenticated SMTP configuration before claiming mail."""
    return bool(
        (config.smtp_host or "").strip()
        and (config.smtp_from_email or "").strip()
        and (config.smtp_username or "").strip()
        and config.smtp_password
        and config.smtp_password.get_secret_value()
        and config.smtp_use_starttls
    )


def build_auth_email(*, recipient: str, purpose: str, token: str) -> EmailMessage:
    """Build a plain-text one-time-token email without logging its contents."""
    if purpose == "email_verification":
        subject = "Verify your PaySplit email address"
        intro = (
            "Use the one-time token below to verify your PaySplit email address. "
            "The token expires after the period stated during registration."
        )
    elif purpose == "password_reset":
        subject = "Reset your PaySplit password"
        intro = "Use the one-time token below to reset your PaySplit password."
    else:
        raise ValueError("Unsupported authentication email purpose.")

    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(
        "Hello,\n\n"
        f"{intro}\n\n"
        f"Your one-time token is:\n{token}\n\n"
        "For security, do not share this token with anyone. "
        "If you did not request this, you can ignore this email.\n\n"
        "PaySplit"
    )
    return message


def send_auth_email(*, recipient: str, purpose: str, token: str, config=settings) -> None:
    """Deliver one auth email over authenticated SMTP with STARTTLS."""
    message = build_auth_email(
        recipient=recipient,
        purpose=purpose,
        token=token,
    )
    message["From"] = config.smtp_from_email

    context = ssl.create_default_context()
    with smtplib.SMTP(
        config.smtp_host,
        config.smtp_port,
        timeout=config.smtp_timeout_seconds,
    ) as server:
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(
            config.smtp_username,
            config.smtp_password.get_secret_value(),
        )
        server.send_message(message)


def process_auth_email_batch(
    *,
    config=settings,
    session_factory: Callable[[], Session] = SessionLocal,
) -> int:
    """Claim, send, and acknowledge a batch of queued authentication emails."""
    if not email_delivery_configured(config):
        return 0

    db = session_factory()
    try:
        event_ids = claim_outbox_events(
            db,
            limit=BATCH_SIZE,
            max_attempts=MAX_ATTEMPTS,
            event_types=(AUTH_EMAIL_EVENT,),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    processed = 0
    for event_id in event_ids:
        event_db = session_factory()
        try:
            event = event_db.get(OutboxEvent, event_id)
            if event is None or not isinstance(event.payload, dict):
                raise ValueError("Authentication email outbox event is invalid.")

            payload = event.payload
            recipient = payload.get("recipient")
            purpose = payload.get("purpose")
            encrypted_token = payload.get("encrypted_token")
            if not all(isinstance(value, str) and value for value in (
                recipient, purpose, encrypted_token
            )):
                raise ValueError("Authentication email outbox payload is incomplete.")

            token = decrypt_auth_email_token(encrypted_token)
            send_auth_email(
                recipient=recipient,
                purpose=purpose,
                token=token,
                config=config,
            )
            complete_outbox_event(event_db, event_id=event_id)
            event_db.commit()
            processed += 1
        except Exception as exc:
            event_db.rollback()
            retry_db = session_factory()
            try:
                retry_outbox_event(
                    retry_db,
                    event_id=event_id,
                    error=f"{type(exc).__name__}: authentication email delivery failed",
                    retryable=not isinstance(exc, ValueError),
                    max_attempts=MAX_ATTEMPTS,
                )
                retry_db.commit()
            except Exception:
                retry_db.rollback()
                logger.exception(
                    "Could not update failed authentication email event %s",
                    event_id,
                )
            finally:
                retry_db.close()
            logger.exception(
                "Authentication email delivery failed for outbox event %s",
                event_id,
                exc_info=exc,
            )
        finally:
            event_db.close()

    return processed


async def run_auth_email_worker() -> None:
    """Poll the transactional outbox while the FastAPI process is running."""
    if not email_delivery_configured(settings):
        logger.warning(
            "Authentication email delivery is disabled: SMTP_HOST, "
            "SMTP_FROM_EMAIL, SMTP_USERNAME and SMTP_PASSWORD must be configured."
        )

    while True:
        try:
            await asyncio.to_thread(process_auth_email_batch)
        except Exception:
            logger.exception("Authentication email outbox polling failed")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
