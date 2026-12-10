import hashlib
import hmac
import json

from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.payout import OutboxEvent, OutboxEventStatus
from tests.conftest import TestingSessionLocal


def _signed_body(payload, secret="paystack-charge-webhook-secret"):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    return raw, signature


def test_paystack_charge_webhook_queues_only_transaction_reference(
    client,
    monkeypatch,
):
    secret = "paystack-charge-webhook-secret"
    monkeypatch.setattr(settings, "salary_account_provider", "paystack")
    monkeypatch.setattr(settings, "paystack_webhook_secret", SecretStr(secret))
    monkeypatch.setattr(settings, "paystack_secret_key", SecretStr(secret))
    payload = {
        "event": "charge.success",
        "data": {
            "reference": "T_CHARGE_001",
            "amount": 250000,
            "authorization": {
                "channel": "dedicated_nuban",
                "receiver_bank_account_number": "0123456789",
            },
            "customer": {"customer_code": "CUS_charge_001"},
        },
    }
    raw, signature = _signed_body(payload, secret)
    url = "/api/v1/webhooks/paystack/salary-account-charge"
    headers = {"x-paystack-signature": signature}

    first = client.post(url, content=raw, headers=headers)
    second = client.post(url, content=raw, headers=headers)

    assert first.status_code == 200
    assert first.json()["verification_queued"] is True
    assert first.json()["duplicate_event"] is False
    assert second.status_code == 200
    assert second.json()["duplicate_event"] is True

    db = TestingSessionLocal()
    try:
        event = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "salary_account.paystack_charge_received"
            )
        )
        assert event is not None
        assert event.status == OutboxEventStatus.PENDING
        assert event.payload["payment_reference"] == "T_CHARGE_001"
        assert "account_number" not in event.payload
        assert "amount_minor" not in event.payload
        assert "customer_code" not in event.payload
    finally:
        db.close()


def test_paystack_charge_webhook_rejects_invalid_signature(client, monkeypatch):
    monkeypatch.setattr(settings, "salary_account_provider", "paystack")
    monkeypatch.setattr(
        settings,
        "paystack_webhook_secret",
        SecretStr("paystack-charge-webhook-secret"),
    )
    response = client.post(
        "/api/v1/webhooks/paystack/salary-account-charge",
        content=b'{"event":"charge.success","data":{"reference":"T_CHARGE_002"}}',
        headers={"x-paystack-signature": "invalid"},
    )
    assert response.status_code == 401
