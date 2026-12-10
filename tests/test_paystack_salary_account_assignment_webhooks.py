import hashlib
import hmac
import json

from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.services.salary_account_encryption import decrypt_salary_account_number
from app.models.salary_provisioning import (
    SalaryProvisioningEvent,
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from tests.conftest import TestingSessionLocal
from tests.test_onboarding import _create_user


def _signed_body(payload, secret="assignment-webhook-test-secret"):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    return raw, signature


def _seed_pending_provisioning():
    user_id, _ = _create_user(email="dva-assignment-owner@example.com")
    db = TestingSessionLocal()
    try:
        request = SalaryProvisioningRequest(
            user_id=user_id,
            idempotency_key="dva-assignment-test-key-0001",
            provider_name="paystack",
            provider_request_reference="CUS_assignment_test_001",
            status=SalaryProvisioningStatus.PENDING,
            requires_reconciliation=True,
            is_simulated=False,
        )
        db.add(request)
        db.commit()
        return user_id, request.id
    finally:
        db.close()


def _success_payload():
    return {
        "event": "dedicatedaccount.assign.success",
        "data": {
            "customer": {"customer_code": "CUS_assignment_test_001"},
            "dedicated_account": {
                "bank": {"name": "Test Bank", "slug": "test-bank"},
                "account_name": "PAYSTACK/TEST USER",
                "account_number": "1234567890",
                "assigned": True,
                "currency": "NGN",
                "active": True,
                "id": 987654,
            },
        },
    }


def _configure_webhook(monkeypatch):
    secret = "assignment-webhook-test-secret"
    monkeypatch.setattr(settings, "salary_account_provider", "paystack")
    monkeypatch.setattr(settings, "paystack_webhook_secret", SecretStr(secret))
    monkeypatch.setattr(settings, "paystack_secret_key", SecretStr(secret))
    monkeypatch.setattr(
        settings,
        "salary_account_encryption_key",
        SecretStr(Fernet.generate_key().decode()),
    )
    return secret


def test_assignment_success_encrypts_account_and_activates_owner_account(
    client,
    monkeypatch,
):
    secret = _configure_webhook(monkeypatch)
    user_id, request_id = _seed_pending_provisioning()
    raw, signature = _signed_body(_success_payload(), secret)

    response = client.post(
        "/api/v1/webhooks/paystack/salary-account-assignment",
        content=raw,
        headers={"x-paystack-signature": signature},
    )

    assert response.status_code == 200
    assert response.json()["account_activated"] is True
    assert response.json()["account_last4"] == "7890"

    db = TestingSessionLocal()
    try:
        account = db.scalar(
            select(SalaryAccount).where(SalaryAccount.user_id == user_id)
        )
        request = db.get(SalaryProvisioningRequest, request_id)
        event = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provisioning_request_id == request_id,
                SalaryProvisioningEvent.event_type == "dedicatedaccount.assign.success",
            )
        )
        assert account is not None
        assert account.status == SalaryAccountStatus.ACTIVE
        assert account.provider_account_reference == "CUS_assignment_test_001"
        assert decrypt_salary_account_number(account.account_number_encrypted) == "1234567890"
        assert account.account_number_encrypted != "1234567890"
        assert "1234567890" not in account.account_number_encrypted
        assert account.account_number_last4 == "7890"
        assert request.status == SalaryProvisioningStatus.SUCCEEDED
        assert request.requires_reconciliation is False
        assert event is not None
        assert event.processing_status.value == "processed"
        assert "1234567890" not in str(event.__dict__)
    finally:
        db.close()


def test_assignment_success_rejects_invalid_signature(client, monkeypatch):
    _configure_webhook(monkeypatch)
    response = client.post(
        "/api/v1/webhooks/paystack/salary-account-assignment",
        content=json.dumps(_success_payload()).encode(),
        headers={"x-paystack-signature": "invalid"},
    )
    assert response.status_code == 401


def test_assignment_success_requires_encryption_key(client, monkeypatch):
    secret = _configure_webhook(monkeypatch)
    monkeypatch.setattr(settings, "salary_account_encryption_key", None)
    _seed_pending_provisioning()
    raw, signature = _signed_body(_success_payload(), secret)

    response = client.post(
        "/api/v1/webhooks/paystack/salary-account-assignment",
        content=raw,
        headers={"x-paystack-signature": signature},
    )
    assert response.status_code == 503


def test_assignment_failed_marks_request_failed(client, monkeypatch):
    secret = _configure_webhook(monkeypatch)
    user_id, request_id = _seed_pending_provisioning()
    payload = {
        "event": "dedicatedaccount.assign.failed",
        "data": {
            "customer": {"customer_code": "CUS_assignment_test_001"},
            "dedicated_account": None,
            "identification": {"status": "success"},
        },
    }
    raw, signature = _signed_body(payload, secret)
    response = client.post(
        "/api/v1/webhooks/paystack/salary-account-assignment",
        content=raw,
        headers={"x-paystack-signature": signature},
    )

    assert response.status_code == 200
    assert response.json()["account_activated"] is False
    db = TestingSessionLocal()
    try:
        request = db.get(SalaryProvisioningRequest, request_id)
        account = db.scalar(
            select(SalaryAccount).where(SalaryAccount.user_id == user_id)
        )
        assert request.status == SalaryProvisioningStatus.FAILED
        assert request.requires_reconciliation is False
        assert account is None
    finally:
        db.close()


def test_assignment_success_duplicate_delivery_is_idempotent(
    client,
    monkeypatch,
):
    secret = _configure_webhook(monkeypatch)
    _seed_pending_provisioning()
    raw, signature = _signed_body(_success_payload(), secret)
    url = "/api/v1/webhooks/paystack/salary-account-assignment"
    headers = {"x-paystack-signature": signature}

    first = client.post(url, content=raw, headers=headers)
    second = client.post(url, content=raw, headers=headers)

    assert first.status_code == 200
    assert first.json()["duplicate_event"] is False
    assert second.status_code == 200
    assert second.json()["duplicate_event"] is True
