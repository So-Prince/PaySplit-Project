import hashlib
import hmac
import json
import time

from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.payout import OutboxEvent, PayoutProviderEvent
from tests.conftest import TestingSessionLocal


def _signature(body: bytes, secret: str, timestamp: int) -> str:
    message = str(timestamp).encode("ascii") + b"." + body
    digest = hmac.new(secret.encode(), message, hashlib.sha512).hexdigest()
    return f"t={timestamp},v1=whk_test:{digest}"


def test_paystack_transfer_webhook_is_verified_and_queued(client, monkeypatch):
    secret = "whsec_test_signing_secret"
    monkeypatch.setattr(settings, "paystack_webhook_secret", SecretStr(secret))
    monkeypatch.setattr(settings, "paystack_secret_key", None)

    body = json.dumps(
        {
            "event": "transfer.success",
            "data": {
                "reference": "paysplit_transfer_reference_001",
                "transfer_code": "TRF_test_001",
                "status": "success",
                "amount": 50000,
                "currency": "NGN",
            },
        },
        separators=(",", ":"),
    ).encode()
    timestamp = int(time.time())
    headers = {
        "Paystack-Signature": _signature(body, secret, timestamp),
        "Content-Type": "application/json",
    }

    response = client.post(
        "/api/v1/webhooks/paystack",
        content=body,
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["queued"] is True

    db = TestingSessionLocal()
    try:
        events = db.scalars(select(PayoutProviderEvent)).all()
        outbox = db.scalars(select(OutboxEvent)).all()
        assert len(events) == 1
        assert len(outbox) == 1
        assert events[0].event_type == "transfer.success"
        assert outbox[0].event_type == "payout.provider_event_received"
        assert outbox[0].payload["reference"] == "paysplit_transfer_reference_001"
        assert "account_number" not in outbox[0].payload
    finally:
        db.close()

    duplicate = client.post(
        "/api/v1/webhooks/paystack",
        content=body,
        headers=headers,
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True


def test_paystack_webhook_rejects_invalid_signature(client, monkeypatch):
    monkeypatch.setattr(
        settings,
        "paystack_webhook_secret",
        SecretStr("whsec_test_signing_secret"),
    )
    monkeypatch.setattr(settings, "paystack_secret_key", None)

    response = client.post(
        "/api/v1/webhooks/paystack",
        content=b'{"event":"transfer.success","data":{"reference":"fake"}}',
        headers={"Paystack-Signature": "t=1,v1=whk_test:bad"},
    )

    assert response.status_code == 401
