import argparse
import logging
import re
import smtplib
import time
from email.message import EmailMessage

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.encryption import decrypt_auth_email_token
from app.models.payout import OutboxEvent
from app.services.payout_outbox import (
    claim_outbox_events,
    complete_outbox_event,
    retry_outbox_event,
)
from app.services.email_outbox import AUTH_EMAIL_EVENT

logger = logging.getLogger("paysplit.workers.emails")


def _smtp_error_details(exc: Exception) -> tuple[int | None, str | None]:
    """Extract safe SMTP diagnostics without exposing message contents."""
    smtp_code = getattr(exc, "smtp_code", None)
    smtp_error = getattr(exc, "smtp_error", None)

    if isinstance(smtp_error, bytes):
        smtp_error = smtp_error.decode("utf-8", errors="replace")

    if smtp_error is not None:
        smtp_error = str(smtp_error)
        smtp_error = re.sub(
            r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}",
            "[redacted-email]",
            smtp_error,
        )
        smtp_error = re.sub(
            r"token=[^&\\s]+",
            "token=[redacted]",
            smtp_error,
            flags=re.IGNORECASE,
        )
        smtp_error = smtp_error[:300]

    return smtp_code, smtp_error


def validate_email_worker_configuration(config=settings) -> None:
    if not config.smtp_host or not config.smtp_from_email:
        raise RuntimeError("Email worker requires SMTP_HOST and SMTP_FROM_EMAIL.")
    smtp_username_configured = bool((config.smtp_username or "").strip())
    smtp_password_configured = bool(
        config.smtp_password and config.smtp_password.get_secret_value()
    )
    if smtp_username_configured != smtp_password_configured:
        raise RuntimeError("SMTP_USERNAME and SMTP_PASSWORD must be configured together.")
    if not smtp_username_configured or not smtp_password_configured:
        raise RuntimeError("Authenticated email delivery requires SMTP_USERNAME and SMTP_PASSWORD.")
    if getattr(config, "app_env", "development").lower() in {"production", "prod", "staging"} and not config.smtp_use_starttls:
        raise RuntimeError("Staging and production email delivery require SMTP STARTTLS.")


def _build_message(event: OutboxEvent, config=settings) -> EmailMessage:
    payload = event.payload
    recipient = payload.get("recipient")
    purpose = payload.get("purpose")
    encrypted_token = payload.get("encrypted_token")
    if not recipient or purpose not in {"email_verification", "password_reset"} or not encrypted_token:
        raise ValueError("Authentication email outbox payload is invalid.")

    token = decrypt_auth_email_token(encrypted_token)
    if purpose == "email_verification":
        subject = "Verify your PaySplit email address"
        instruction = (
            "Use the one-time token below to verify your email address. "
            "Open your PaySplit API documentation, find POST "
            "/api/v1/auth/verify-email, and submit this JSON body."
        )
    else:
        subject = "Reset your PaySplit password"
        instruction = (
            "Use the one-time token below to reset your password. "
            "Submit it to POST /api/v1/auth/reset-password using the "
            "password-reset request schema."
        )

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.smtp_from_email
    message["To"] = recipient
    message["Message-ID"] = f"<paysplit-auth-{event.id}@{config.smtp_from_email.split('@')[-1]}>"
    message.set_content(
        f"{instruction}\\n\\n"
        f"Token: {token}\\n\\n"
        'For email verification, use {"token": "YOUR_TOKEN"} as the request body.\\n'
        "If you did not request this, you can ignore this email."
    )
    return message


def _send_message(message: EmailMessage, config=settings) -> None:
    with smtplib.SMTP(
        config.smtp_host,
        config.smtp_port,
        timeout=config.smtp_timeout_seconds,
    ) as client:
        client.ehlo()
        if config.smtp_use_starttls:
            client.starttls()
            client.ehlo()
        if config.smtp_username and config.smtp_password:
            client.login(
                config.smtp_username,
                config.smtp_password.get_secret_value(),
            )
        client.send_message(message)


def run_email_worker_once(*, config=settings, session_factory=SessionLocal, limit=20) -> dict[str, int]:
    validate_email_worker_configuration(config)
    claim_db = session_factory()
    try:
        event_ids = claim_outbox_events(
            claim_db, limit=limit, event_types=(AUTH_EMAIL_EVENT,)
        )
        claim_db.commit()
    except Exception:
        claim_db.rollback()
        raise
    finally:
        claim_db.close()

    sent = failed = 0
    for event_id in event_ids:
        try:
            read_db = session_factory()
            try:
                event = read_db.scalar(
                    select(OutboxEvent).where(OutboxEvent.id == event_id)
                )
                if event is None:
                    raise RuntimeError("Claimed email outbox event disappeared.")
                message = _build_message(event, config)
            finally:
                read_db.close()

            _send_message(message, config)
        except Exception as exc:
            state_db = session_factory()
            try:
                failed_event = retry_outbox_event(
                    state_db,
                    event_id=event_id,
                    error=f"Email delivery failed: {type(exc).__name__}",
                    retryable=True,
                )
                if failed_event.status.value == "failed":
                    failed_event.payload = {"delivery": "failed"}
                state_db.commit()
            except Exception:
                state_db.rollback()
                raise
            finally:
                state_db.close()
            failed += 1
            smtp_code, smtp_response = _smtp_error_details(exc)
            logger.warning(
                "Email delivery failed for outbox event %s: "
                "exception_type=%s smtp_code=%s smtp_response=%s",
                event_id,
                type(exc).__name__,
                smtp_code,
                smtp_response or "unavailable",
            )
            continue

        state_db = session_factory()
        try:
            completed_event = complete_outbox_event(state_db, event_id=event_id)
            # Remove encrypted one-time tokens immediately after successful delivery.
            completed_event.payload = {"delivery": "sent"}
            state_db.commit()
        except Exception:
            state_db.rollback()
            raise
        finally:
            state_db.close()
        sent += 1

    return {"claimed": len(event_ids), "sent": sent, "failed": failed}


def main() -> None:
    parser = argparse.ArgumentParser(description="Deliver PaySplit transactional auth emails.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-interval", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=20)
    args = parser.parse_args()
    if args.poll_interval < 1 or not 1 <= args.batch_size <= 100:
        raise SystemExit("Poll interval must be positive and batch size must be 1-100.")
    validate_email_worker_configuration()
    logging.basicConfig(level=settings.log_level.upper())
    while True:
        result = run_email_worker_once(limit=args.batch_size)
        logger.info("Email worker cycle completed: %s", result)
        if args.once:
            break
        time.sleep(args.poll_interval)


if __name__ == "__main__":
    main()
