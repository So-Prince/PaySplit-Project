import hashlib
import hmac
import json

from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.payout import OutboxEvent, PayoutProviderEvent
from tests.conftest import TestingSessionLocal


def _disbursement_payload():
    return {
        "eventType": "SUCCESSFUL_DISBURSEMENT",
        "eventData": {
            "amount": 5000,
            "fee": 10.75,
            "transactionReference": "MFDS|SANDBOX|TXN|001",
            "reference": "paysplit-transfer-reference-001",
            "status": "SUCCESS",
            "currency": "NGN",
            "destinationAccountNumber": "0123456789",
            "destinationAccountName": "Sensitive Customer Name",
        },
    }


def test_monnify_disbursement_webhook_queues_minimal_status_lookup(client, monkeypatch):
    monkeypatch.setattr(settings, "payout_provider", "monnify")
    monkeypatch.setattr(settings, "monnify_env", "sandbox")
    body = json.dumps(_disbursement_payload()).encode()

    response = client.post(
        "/api/v1/webhooks/payouts/monnify",
        content=body,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200
    assert response.json()["queued"] is True

    db = TestingSessionLocal()
    try:
        event = db.scalar(select(PayoutProviderEvent).where(
            PayoutProviderEvent.provider == "monnify"
        ))
        outbox = db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_type == "monnify.payout.provider_event_received"
        ))
        assert event is not None
        assert event.transfer_reference == "paysplit-transfer-reference-001"
        assert outbox is not None
        assert outbox.payload["event_id"] == event.provider_event_id
        assert "destinationAccountNumber" not in str(outbox.payload)
        assert "Sensitive Customer Name" not in str(outbox.payload)
    finally:
        db.close()


def test_monnify_disbursement_webhook_rejects_invalid_hmac(client, monkeypatch):
    monkeypatch.setattr(settings, "payout_provider", "monnify")
    monkeypatch.setattr(settings, "monnify_env", "sandbox")
    monkeypatch.setattr(settings, "monnify_secret_key", SecretStr("test-secret"))
    body = json.dumps(_disbursement_payload()).encode()
    response = client.post(
        "/api/v1/webhooks/payouts/monnify",
        content=body,
        headers={
            "content-type": "application/json",
            "monnify-signature": "0" * 128,
        },
    )
    assert response.status_code == 401


def test_monnify_disbursement_webhook_accepts_valid_hmac(client, monkeypatch):
    monkeypatch.setattr(settings, "payout_provider", "monnify")
    monkeypatch.setattr(settings, "monnify_env", "sandbox")
    secret = "test-secret-for-monnify-webhook"
    monkeypatch.setattr(settings, "monnify_secret_key", SecretStr(secret))
    body = json.dumps(_disbursement_payload(), separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
    response = client.post(
        "/api/v1/webhooks/payouts/monnify",
        content=body,
        headers={
            "content-type": "application/json",
            "monnify-signature": signature,
        },
    )
    assert response.status_code == 200
