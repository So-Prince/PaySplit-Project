from types import SimpleNamespace

import pytest

from app.workers import emails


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
    assert "Provider fee: NGN 2.50" in body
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
