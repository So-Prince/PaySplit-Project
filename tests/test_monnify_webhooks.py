import hashlib
import hmac
import json

from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.journal import JournalTransaction
from app.models.payout import OutboxEvent, OutboxEventStatus
from tests.conftest import TestingSessionLocal


def _collection_payload():
    return {
        "eventType": "SUCCESSFUL_TRANSACTION",
        "eventData": {
            "product": {
                "reference": "ps_dva_user1_reference1234567890",
                "type": "RESERVED_ACCOUNT",
            },
            "transactionReference": "MNFY|SANDBOX|TXN|000001",
            "paymentReference": "MNFY|SANDBOX|PAY|000001",
            "amountPaid": 500000,
            "currency": "NGN",
            "paymentStatus": "PAID",
            "customer": {"name": "Must not be stored", "email": "customer@example.test"},
        },
    }


def test_monnify_collection_webhook_queues_minimal_event_and_deduplicates(
    client, monkeypatch
):
    monkeypatch.setattr(settings, "payment_webhook_provider", "monnify")
    monkeypatch.setattr(settings, "monnify_env", "sandbox")
    body = json.dumps(_collection_payload()).encode()

    first = client.post(
        "/api/v1/webhooks/payments/monnify",
        content=body,
        headers={"content-type": "application/json"},
    )
    assert first.status_code == 200
    assert first.json()["verification_queued"] is True
    assert first.json()["duplicate_event"] is False

    second = client.post(
        "/api/v1/webhooks/payments/monnify",
        content=body,
        headers={"content-type": "application/json"},
    )
    assert second.status_code == 200
    assert second.json()["duplicate_event"] is True

    db = TestingSessionLocal()
    try:
        events = db.scalars(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "monnify.successful_transaction"
            )
        ).all()
        assert len(events) == 1
        assert events[0].status == OutboxEventStatus.PENDING
        assert events[0].payload["provider"] == "monnify"
        assert events[0].payload["transaction_reference"] == "MNFY|SANDBOX|TXN|000001"
        assert events[0].payload["signature_verified"] is False
        assert "amountPaid" not in str(events[0].payload)
        assert "customer" not in events[0].payload
        assert db.query(JournalTransaction).count() == 0
    finally:
        db.close()


def test_monnify_webhook_rejects_invalid_supplied_signature(client, monkeypatch):
    monkeypatch.setattr(settings, "payment_webhook_provider", "monnify")
    monkeypatch.setattr(settings, "monnify_env", "sandbox")
    monkeypatch.setattr(settings, "monnify_secret_key", SecretStr("sandbox-secret"))
    body = json.dumps(_collection_payload()).encode()

    response = client.post(
        "/api/v1/webhooks/payments/monnify",
        content=body,
        headers={
            "content-type": "application/json",
            "monnify-signature": "0" * 128,
        },
    )
    assert response.status_code == 401



def test_valid_hmac_marks_monnify_webhook_as_authenticated(client, monkeypatch):
    monkeypatch.setattr(settings, "payment_webhook_provider", "monnify")
    monkeypatch.setattr(settings, "monnify_env", "sandbox")
    secret = "sandbox-webhook-test-secret"
    monkeypatch.setattr(settings, "monnify_secret_key", SecretStr(secret))
    body = json.dumps(_collection_payload(), separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()

    response = client.post(
        "/api/v1/webhooks/payments/monnify",
        content=body,
        headers={
            "content-type": "application/json",
            "monnify-signature": signature,
        },
    )
    assert response.status_code == 200

    db = TestingSessionLocal()
    try:
        event = db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_type == "monnify.successful_transaction"
        ))
        assert event is not None
        assert event.payload["signature_verified"] is True
    finally:
        db.close()
