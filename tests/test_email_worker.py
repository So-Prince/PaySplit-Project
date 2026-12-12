from types import SimpleNamespace

from pydantic import SecretStr
from sqlalchemy import select

import pytest

from app.workers import emails
from app.models.notification_preferences import NotificationPreference
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.models.user import User
from app.services.email_outbox import NOTIFICATION_EMAIL_EVENT
from app.services.notifications import create_notification
from tests.conftest import TestingSessionLocal


def test_email_worker_fails_closed_without_smtp():
    with pytest.raises(RuntimeError):
        emails.validate_email_worker_configuration(
            SimpleNamespace(smtp_host=None, smtp_from_email=None, smtp_username=None, smtp_password=None)
        )


def test_email_worker_requires_username_password_pair():
    with pytest.raises(RuntimeError):
        emails.validate_email_worker_configuration(
            SimpleNamespace(smtp_host="smtp.example.test", smtp_from_email="noreply@example.test",
                             smtp_username="user", smtp_password=None)
        )


def test_build_verification_email_uses_encrypted_token(monkeypatch):
    monkeypatch.setattr(emails, "decrypt_auth_email_token", lambda value: "one-time-token")
    event = SimpleNamespace(
        id=12,
        payload={"recipient":"person@example.test","purpose":"email_verification","encrypted_token":"ciphertext"},
    )
    config = SimpleNamespace(
        frontend_base_url="https://app.example.test/",
        smtp_from_email="noreply@example.test",
    )
    message = emails._build_message(event, config)
    assert message["To"] == "person@example.test"
    assert "one-time-token" in message.get_content()
    assert message["Subject"] == "Welcome to PaySplit — verify your email address"


def test_build_email_rejects_invalid_payload():
    event = SimpleNamespace(id=1, payload={"recipient":"x@example.test","purpose":"unknown"})
    with pytest.raises(ValueError):
        emails._build_message(event, SimpleNamespace(frontend_base_url="http://localhost:3000",
                                                       smtp_from_email="noreply@example.test"))


def test_smtp_error_diagnostics_redact_addresses_and_tokens():
    smtp_error = SimpleNamespace(
        smtp_code=550,
        smtp_error=(
            b"delivery rejected for person@example.test "
            b"token=super-secret-token"
        ),
    )

    code, response = emails._smtp_error_details(smtp_error)

    assert code == 550
    assert "person@example.test" not in response
    assert "super-secret-token" not in response
    assert "[redacted-email]" in response
    assert "token=[redacted]" in response


def test_smtp_error_diagnostics_bound_provider_response_length():
    smtp_error = SimpleNamespace(
        smtp_code=451,
        smtp_error="x" * 1000,
    )

    code, response = emails._smtp_error_details(smtp_error)

    assert code == 451
    assert len(response) == 300


def test_email_worker_requires_authenticated_smtp():
    with pytest.raises(RuntimeError, match="Authenticated email delivery"):
        emails.validate_email_worker_configuration(
            SimpleNamespace(
                smtp_host="smtp.example.test",
                smtp_from_email="noreply@example.test",
                smtp_username=None,
                smtp_password=None,
                app_env="staging",
                smtp_use_starttls=True,
            )
        )



def test_build_successful_disbursement_receipt_masks_destination_account():
    event = SimpleNamespace(
        id=22,
        event_type="notification.email_requested",
        payload={
            "recipient": "person@example.test",
            "template": "beneficiary_payout_successful",
            "data": {
                "currency_code": "NGN",
                "amount_minor": 1250000,
                "beneficiary_name": "Family recipient",
                "bank_name": "Test Bank",
                "account_number_last4": "4321",
                "transaction_reference": "payout-reference-22",
                "provider_reference": "provider-transfer-22",
                "provider_fee_minor": 250,
                "confirmed_at": "2026-12-12T09:00:00+00:00",
            },
        },
    )
    config = SimpleNamespace(smtp_from_email="noreply@example.test")
    message = emails._build_message(event, config)
    body = message.get_content()
    assert message["Subject"] == "PaySplit disbursement receipt"
    assert "NGN 12,500.00" in body
    assert "account ending 4321" in body
    assert "payout-reference-22" in body
    assert "provider-transfer-22" in body
    assert "Provider processing fee (paid by PaySplit): NGN 2.50" in body
    assert "2026-12-12T09:00:00+00:00" in body
    assert "Source: PaySplit Salary Account" in body
    assert "encrypted" not in body


def test_build_failed_transfer_email_does_not_expose_provider_error():
    event = SimpleNamespace(
        id=23,
        event_type="notification.email_requested",
        payload={
            "recipient": "person@example.test",
            "template": "beneficiary_payout_failed",
            "data": {
                "currency_code": "NGN",
                "amount_minor": 500000,
                "transaction_reference": "failed-ref",
            },
        },
    )
    config = SimpleNamespace(smtp_from_email="noreply@example.test")
    message = emails._build_message(event, config)
    body = message.get_content()
    assert "restored to your PaySplit Salary Account" in body
    assert "provider response" not in body
    assert "failed-ref" in body


def test_build_monthly_summary_email_uses_authoritative_aggregates():
    event = SimpleNamespace(
        id=24,
        event_type="notification.email_requested",
        payload={
            "recipient": "person@example.test",
            "template": "monthly_split_summary",
            "data": {
                "period_label": "November 2026",
                "currency_code": "NGN",
                "salary_received_minor": 30000000,
                "salary_payment_count": 1,
                "allocated_minor": 12500000,
                "successful_disbursements_minor": 5000000,
                "split_count": 2,
            },
        },
    )
    config = SimpleNamespace(smtp_from_email="noreply@example.test")
    message = emails._build_message(event, config)
    body = message.get_content()
    assert "November 2026" in message["Subject"]
    assert "NGN 300,000.00" in body
    assert "NGN 125,000.00" in body
    assert "NGN 50,000.00" in body
    assert "Split executions: 2" in body


def test_notification_email_rejects_unsupported_template():
    event = SimpleNamespace(
        id=25,
        event_type="notification.email_requested",
        payload={
            "recipient": "person@example.test",
            "template": "unknown_template",
            "data": {},
        },
    )
    with pytest.raises(ValueError, match="Unsupported transactional email"):
        emails._build_message(event, SimpleNamespace(smtp_from_email="noreply@example.test"))



def test_worker_suppresses_queued_optional_email_after_customer_opts_out(monkeypatch):
    db = TestingSessionLocal()
    try:
        user = User(
            email="queued-email-optout@example.test",
            password_hash="test-hash",
            is_email_verified=True,
            is_active=True,
        )
        db.add(user)
        db.flush()
        notification = create_notification(
            db,
            user_id=user.id,
            notification_type="salary_received",
            title="Salary received",
            body="Your salary was credited.",
            deduplication_key="queued-email-optout-event",
            data={"currency_code": "NGN", "amount_minor": 100000},
        )
        event = db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_type == NOTIFICATION_EMAIL_EVENT,
        ))
        assert event is not None

        preferences = NotificationPreference(
            user_id=user.id,
            salary_received_email_enabled=False,
        )
        db.add(preferences)
        db.commit()
        event_id = event.id
    finally:
        db.close()

    sent_messages = []
    monkeypatch.setattr(emails, "_send_message", lambda message, config: sent_messages.append(message))
    config = SimpleNamespace(
        smtp_host="smtp.example.test",
        smtp_from_email="noreply@example.test",
        smtp_username="smtp-user",
        smtp_password=SecretStr("smtp-password"),
        smtp_use_starttls=True,
        app_env="test",
        smtp_timeout_seconds=5,
    )
    result = emails.run_email_worker_once(
        config=config,
        session_factory=TestingSessionLocal,
    )
    assert result == {"claimed": 1, "sent": 0, "failed": 0, "suppressed": 1}
    assert sent_messages == []

    db = TestingSessionLocal()
    try:
        event = db.get(OutboxEvent, event_id)
        assert event.status == OutboxEventStatus.COMPLETED
        assert event.payload == {"delivery": "suppressed_by_preference"}
    finally:
        db.close()



def test_build_admin_password_recovery_email_uses_encrypted_single_use_token(monkeypatch):
    monkeypatch.setattr(emails, "decrypt_auth_email_token", lambda value: "admin-one-time-token")
    event = SimpleNamespace(
        id=77,
        payload={
            "recipient": "admin@example.test",
            "purpose": "admin_password_reset",
            "encrypted_token": "ciphertext",
        },
    )
    config = SimpleNamespace(smtp_from_email="noreply@example.test")
    message = emails._build_message(event, config)
    assert message["To"] == "admin@example.test"
    assert message["Subject"] == "PaySplit administrator password recovery"
    assert "admin-one-time-token" in message.get_content()
    assert "authenticator-app MFA code" in message.get_content()
    assert "/api/v1/admin/password/reset" in message.get_content()
