import hashlib
import hmac
import json

from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.models.salary_provisioning import (
    SalaryProvisioningEvent,
    SalaryProvisioningEventStatus,
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from tests.conftest import TestingSessionLocal
from tests.test_onboarding import _create_user


def _signed_body(payload, secret="paystack-webhook-test-secret"):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(
        secret.encode(),
        raw,
        hashlib.sha512,
    ).hexdigest()
    return raw, signature


def test_paystack_identification_webhook_requires_valid_signature(
    client,
    monkeypatch,
):
    monkeypatch.setattr(settings, "salary_account_provider", "paystack")
    monkeypatch.setattr(
        settings,
        "paystack_webhook_secret",
        SecretStr("paystack-webhook-test-secret"),
    )
    response = client.post(
        "/api/v1/webhooks/paystack/salary-account-identification",
        content=b'{"event":"customeridentification.success","data":{}}',
        headers={"x-paystack-signature": "invalid"},
    )
    assert response.status_code == 401


def test_paystack_identification_webhook_records_correlated_event(
    client,
    monkeypatch,
):
    secret = "paystack-webhook-test-secret"
    monkeypatch.setattr(settings, "salary_account_provider", "paystack")
    monkeypatch.setattr(settings, "paystack_webhook_secret", SecretStr(secret))
    monkeypatch.setattr(settings, "paystack_secret_key", SecretStr(secret))
    user_id, _ = _create_user(email="paystack-webhook-owner@example.com")

    db = TestingSessionLocal()
    try:
        request_record = SalaryProvisioningRequest(
            user_id=user_id,
            idempotency_key="paystack-webhook-request-001",
            provider_name="paystack",
            provider_request_reference="CUS_test_webhook_001",
            status=SalaryProvisioningStatus.PENDING,
            is_simulated=False,
        )
        db.add(request_record)
        db.commit()
        request_id = request_record.id
    finally:
        db.close()

    payload = {
        "event": "customeridentification.success",
        "data": {"customer": {"customer_code": "CUS_test_webhook_001"}},
    }
    raw, signature = _signed_body(payload, secret)
    response = client.post(
        "/api/v1/webhooks/paystack/salary-account-identification",
        content=raw,
        headers={"x-paystack-signature": signature},
    )

    assert response.status_code == 200
    assert response.json()["accepted"] is True
    assert response.json()["correlated"] is True
    assert response.json()["processing_status"] == "received"

    db = TestingSessionLocal()
    try:
        event = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provisioning_request_id == request_id
            )
        )
        assert event is not None
        assert event.event_type == "customeridentification.success"
        assert event.processing_status == SalaryProvisioningEventStatus.RECEIVED
        assert event.processing_error is None
        queued = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == str(event.id)
            )
        )
        assert queued is not None
        assert queued.status == OutboxEventStatus.PENDING
        assert queued.payload["customer_code"] == "CUS_test_webhook_001"
        assert "bvn" not in queued.payload
    finally:
        db.close()


def test_paystack_identification_webhook_is_idempotent_and_does_not_store_raw_body(
    client,
    monkeypatch,
):
    secret = "paystack-webhook-test-secret"
    monkeypatch.setattr(settings, "salary_account_provider", "paystack")
    monkeypatch.setattr(settings, "paystack_webhook_secret", SecretStr(secret))
    monkeypatch.setattr(settings, "paystack_secret_key", SecretStr(secret))
    payload = {
        "event": "customeridentification.failed",
        "data": {"customer_code": "CUS_unmatched_001", "bvn": "11111111111"},
    }
    raw, signature = _signed_body(payload, secret)
    url = "/api/v1/webhooks/paystack/salary-account-identification"
    headers = {"x-paystack-signature": signature}

    first = client.post(url, content=raw, headers=headers)
    second = client.post(url, content=raw, headers=headers)

    assert first.status_code == 200
    assert first.json()["duplicate_event"] is False
    assert first.json()["correlated"] is False
    assert second.status_code == 200
    assert second.json()["duplicate_event"] is True

    db = TestingSessionLocal()
    try:
        events = db.scalars(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "paystack"
            )
        ).all()
        assert len(events) == 1
        assert events[0].processing_error
        assert not hasattr(events[0], "raw_payload")
        assert "11111111111" not in str(events[0].__dict__)
    finally:
        db.close()
