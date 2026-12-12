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
from app.models.notification_preferences import NotificationPreference
from app.services.payout_outbox import (
    claim_outbox_events,
    complete_outbox_event,
    retry_outbox_event,
)
from app.services.email_outbox import AUTH_EMAIL_EVENT, NOTIFICATION_EMAIL_EVENT

logger = logging.getLogger("paysplit.workers.emails")


OPTIONAL_TEMPLATE_PREFERENCES = {
    "salary_received": "salary_received_email_enabled",
    "beneficiary_payout_successful": "successful_disbursement_email_enabled",
    "monthly_split_summary": "monthly_split_summary_email_enabled",
}


def _suppressed_by_current_preference(db, event: OutboxEvent) -> bool:
    if event.event_type != NOTIFICATION_EMAIL_EVENT:
        return False
    payload = event.payload or {}
    preference_field = OPTIONAL_TEMPLATE_PREFERENCES.get(payload.get("template"))
    if preference_field is None:
        return False

    aggregate_id = str(event.aggregate_id or "")
    prefix, separator, user_id_text = aggregate_id.partition(":")
    if prefix != "user" or not separator or not user_id_text.isdigit():
        raise ValueError("Notification email aggregate reference is invalid.")

    preferences = db.scalar(
        select(NotificationPreference).where(
            NotificationPreference.user_id == int(user_id_text)
        )
    )
    return preferences is not None and not getattr(preferences, preference_field)


def _smtp_error_details(exc: Exception) -> tuple[int | None, str | None]:
    """Extract safe SMTP diagnostics without exposing message contents."""
    smtp_code = getattr(exc, "smtp_code", None)
    smtp_error = getattr(exc, "smtp_error", None)

    if isinstance(smtp_error, bytes):
        smtp_error = smtp_error.decode("utf-8", errors="replace")

    if smtp_error is not None:
        smtp_error = str(smtp_error)
        smtp_error = re.sub(
            r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
            "[redacted-email]",
            smtp_error,
        )
        smtp_error = re.sub(
            r"token=[^&\s]+",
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


def _money_text(data: dict, field: str = "amount_minor") -> str:
    amount = data.get(field)
    currency = data.get("currency_code")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
        raise ValueError("Transactional email amount is invalid.")
    if not isinstance(currency, str) or len(currency) != 3 or not currency.isalpha():
        raise ValueError("Transactional email currency is invalid.")
    return f"{currency.upper()} {amount / 100:,.2f}"


def _build_notification_message(event: OutboxEvent, config=settings) -> EmailMessage:
    payload = event.payload or {}
    recipient = payload.get("recipient")
    template = payload.get("template")
    data = payload.get("data")
    if not isinstance(recipient, str) or "@" not in recipient:
        raise ValueError("Notification email recipient is invalid.")
    if not isinstance(data, dict):
        raise ValueError("Notification email data is invalid.")

    if template == "salary_received":
        amount = _money_text(data)
        subject = "PaySplit salary received"
        body = (
            f"We have confirmed a salary payment of {amount} into your "
            "PaySplit Salary Account. Your split activity is available in the app."
        )
    elif template == "beneficiary_payout_successful":
        amount = _money_text(data)
        beneficiary = str(data.get("beneficiary_name") or "your beneficiary")[:150]
        bank = str(data.get("bank_name") or "the selected bank")[:150]
        last4 = str(data.get("account_number_last4") or "")
        if not (len(last4) == 4 and last4.isdigit()):
            raise ValueError("Disbursement receipt destination mask is invalid.")
        reference = str(data.get("transaction_reference") or "")[:64]
        provider_reference = str(data.get("provider_reference") or "")[:100]
        fee_minor = data.get("provider_fee_minor", 0)
        confirmed_at = str(data.get("confirmed_at") or "")[:40]
        if isinstance(fee_minor, bool) or not isinstance(fee_minor, int) or fee_minor < 0:
            raise ValueError("Disbursement receipt fee is invalid.")
        fee = _money_text({
            "currency_code": data.get("currency_code"),
            "amount_minor": fee_minor,
        })
        subject = "PaySplit disbursement receipt"
        body = (
            f"Your transfer of {amount} to {beneficiary} at {bank} "
            f"(account ending {last4}) was confirmed successful.\n\n"
            f"PaySplit reference: {reference or 'Available in your transaction history'}\n"
            f"Provider reference: {provider_reference or 'Not supplied'}\n"
            f"Provider processing fee (paid by PaySplit): {fee}\n"
            f"Confirmed at: {confirmed_at or 'See transaction history'}\n"
            "Source: PaySplit Salary Account\n"
            "This receipt reflects the confirmed transaction record."
        )
    elif template == "beneficiary_payout_failed":
        amount = _money_text(data)
        reference = str(data.get("transaction_reference") or "")[:64]
        subject = "PaySplit transfer could not be completed"
        body = (
            f"A beneficiary transfer of {amount} could not be completed. "
            "The reserved amount has been restored to your PaySplit Salary Account.\n\n"
            f"PaySplit reference: {reference or 'Available in your transaction history'}\n"
            "You can review the transaction and its next steps in the PaySplit app."
        )
    elif template == "beneficiary_payout_reversed":
        amount = _money_text(data)
        subject = "PaySplit transfer reversal notice"
        body = (
            f"A previously successful beneficiary transfer of {amount} was reversed. "
            "The corresponding salary allocation has been restored. "
            "Please review the transaction history in your PaySplit app."
        )
    elif template == "verification_result":
        result = data.get("status")
        messages = {
            "approved": ("Identity verification approved", "Your identity verification was approved. Your account can proceed to the next eligible setup step."),
            "rejected": ("Identity verification unsuccessful", "Your identity verification was not approved. Please review the required next steps in the PaySplit app."),
            "action_required": ("Action required for identity verification", "Your identity verification needs further action. Please open PaySplit to review the next steps."),
            "reverification_required": ("Identity reverification required", "PaySplit requires you to complete identity reverification. Please open the app to continue."),
        }
        if result not in messages:
            raise ValueError("Verification result email status is unsupported.")
        subject, body = messages[result]
    elif template == "monthly_split_summary":
        period = str(data.get("period_label") or "")
        if not period or len(period) > 30:
            raise ValueError("Monthly summary period is invalid.")
        salary = _money_text(data, "salary_received_minor")
        allocated = _money_text(data, "allocated_minor")
        disbursed = _money_text(data, "successful_disbursements_minor")
        split_count = data.get("split_count")
        payment_count = data.get("salary_payment_count")
        if isinstance(split_count, bool) or not isinstance(split_count, int) or split_count < 0:
            raise ValueError("Monthly summary split count is invalid.")
        if isinstance(payment_count, bool) or not isinstance(payment_count, int) or payment_count < 0:
            raise ValueError("Monthly summary salary payment count is invalid.")
        subject = f"Your PaySplit summary for {period}"
        body = (
            f"Here is your PaySplit summary for {period}.\n\n"
            f"Salary received: {salary} across {payment_count} payment(s)\n"
            f"Successfully allocated: {allocated}\n"
            f"Successful beneficiary transfers: {disbursed}\n"
            f"Split executions: {split_count}\n\n"
            "This summary is based on PaySplit's posted financial records."
        )
    else:
        raise ValueError("Unsupported transactional email template.")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.smtp_from_email
    message["To"] = recipient
    message["Message-ID"] = f"<paysplit-notification-{event.id}@{config.smtp_from_email.split('@')[-1]}>"
    message.set_content(body)
    return message


def _build_message(event: OutboxEvent, config=settings) -> EmailMessage:
    event_type = getattr(event, "event_type", AUTH_EMAIL_EVENT)
    if event_type == NOTIFICATION_EMAIL_EVENT:
        return _build_notification_message(event, config)

    if event_type != AUTH_EMAIL_EVENT:
        raise ValueError("Unsupported email outbox event type.")

    payload = event.payload
    recipient = payload.get("recipient")
    purpose = payload.get("purpose")
    encrypted_token = payload.get("encrypted_token")
    if not recipient or purpose not in {"email_verification", "password_reset", "admin_password_reset"} or not encrypted_token:
        raise ValueError("Authentication email outbox payload is invalid.")

    token = decrypt_auth_email_token(encrypted_token)
    if purpose == "email_verification":
        subject = "Welcome to PaySplit — verify your email address"
        instruction = (
            "Welcome to PaySplit. Use the one-time token below to verify your "
            "email address. Open your PaySplit app and submit it to the email "
            "verification endpoint."
        )
    elif purpose == "password_reset":
        subject = "Reset your PaySplit password"
        instruction = (
            "Use the one-time token below to reset your password. "
            "Submit it to POST /api/v1/auth/reset-password using the "
            "password-reset request schema."
        )
    else:
        subject = "PaySplit administrator password recovery"
        instruction = (
            "A password recovery was requested for your administrator account. "
            "Use this one-time token with POST /api/v1/admin/password/reset "
            "and your current authenticator-app MFA code. "
            "If you did not request this, contact your security administrator."
        )

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.smtp_from_email
    message["To"] = recipient
    message["Message-ID"] = f"<paysplit-auth-{event.id}@{config.smtp_from_email.split('@')[-1]}>"
    message.set_content(
        f"{instruction}\n\n"
        f"Token: {token}\n\n"
        'For email verification, use {"token": "YOUR_TOKEN"} as the request body.\n'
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
            claim_db, limit=limit, event_types=(AUTH_EMAIL_EVENT, NOTIFICATION_EMAIL_EVENT)
        )
        claim_db.commit()
    except Exception:
        claim_db.rollback()
        raise
    finally:
        claim_db.close()

    sent = failed = suppressed = 0
    for event_id in event_ids:
        try:
            read_db = session_factory()
            try:
                event = read_db.scalar(
                    select(OutboxEvent).where(OutboxEvent.id == event_id)
                )
                if event is None:
                    raise RuntimeError("Claimed email outbox event disappeared.")
                suppress_email = _suppressed_by_current_preference(read_db, event)
                message = None if suppress_email else _build_message(event, config)
            finally:
                read_db.close()

            if suppress_email:
                state_db = session_factory()
                try:
                    suppressed_event = complete_outbox_event(state_db, event_id=event_id)
                    suppressed_event.payload = {"delivery": "suppressed_by_preference"}
                    state_db.commit()
                except Exception:
                    state_db.rollback()
                    raise
                finally:
                    state_db.close()
                suppressed += 1
                continue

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

    return {"claimed": len(event_ids), "sent": sent, "failed": failed, "suppressed": suppressed}


def main() -> None:
    parser = argparse.ArgumentParser(description="Deliver PaySplit authentication and transactional notification emails.")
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
