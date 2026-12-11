import hashlib
import hmac
import pytest
import json
import time

from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.payout import OutboxEvent, PayoutProviderEvent
from app.models.salary_provisioning import SalaryProvisioningEvent
from tests.conftest import TestingSessionLocal

from app.providers.hepaid_webhooks import verify_hepaid_signature


def _header(body: bytes, secret: str, timestamp: int) -> str:
    digest = hmac.new(
        secret.encode(),
        str(timestamp).encode() + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


def test_valid_hepaid_signature_uses_raw_body_and_whsec_secret():
    body = b'{ "id":"evt_1", "type":"ping" }'
    secret = "whsec_test_secret"
    header = _header(body, secret, 1_800_000_000)
    assert verify_hepaid_signature(
        raw_body=body, signature_header=header,
        signing_secret=secret, now_timestamp=1_800_000_000,
    )


def test_signature_rejects_body_mutation():
    body = b'{"id":"evt_1"}'
    header = _header(body, "whsec_secret", 1_800_000_000)
    assert not verify_hepaid_signature(
        raw_body=b'{"id": "evt_1"}', signature_header=header,
        signing_secret="whsec_secret", now_timestamp=1_800_000_000,
    )


def test_signature_rejects_stale_timestamp_and_malformed_header():
    body = b'{"id":"evt_1"}'
    header = _header(body, "whsec_secret", 1_800_000_000)
    assert not verify_hepaid_signature(
        raw_body=body, signature_header=header,
        signing_secret="whsec_secret", now_timestamp=1_800_000_301,
    )
    assert not verify_hepaid_signature(
        raw_body=body, signature_header="v1=abc",
        signing_secret="whsec_secret", now_timestamp=1_800_000_000,
    )


def _signed_event_headers(body: bytes, event_id: str, event_type: str, secret: str):
    timestamp = int(time.time())
    return {
        "HePaid-Signature": _header(body, secret, timestamp),
        "HePaid-Event-Id": event_id,
        "HePaid-Event-Type": event_type,
        "Content-Type": "application/json",
    }


def test_hepaid_virtual_account_credit_is_deduplicated_and_queued(
    client, monkeypatch
):
    secret = "whsec_test_webhook_secret"
    monkeypatch.setattr(settings, "hepaid_webhook_secret", SecretStr(secret))
    monkeypatch.setattr(
        settings, "hepaid_secret_key", SecretStr("hp_test_sk_unit_test_only")
    )
    event = {
        "id": "evt_collection_001",
        "type": "virtual_account.credited",
        "createdAt": "2026-12-10T08:00:00+00:00",
        "mode": "Test",
        "data": {
            "transaction": {
                "reference": "salary_payment_001",
                "status": "Succeeded",
                "amount": 125000,
                "amountPaid": 125000,
                "fee": 0,
                "currency": "NGN",
            },
            "virtualAccount": {
                "reference": "salary_account_001",
                "status": "Active",
            },
        },
    }
    body = json.dumps(event, separators=(",", ":")).encode()
    headers = _signed_event_headers(
        body, event["id"], event["type"], secret
    )

    first = client.post(
        "/api/v1/webhooks/hepaid", content=body, headers=headers
    )
    second = client.post(
        "/api/v1/webhooks/hepaid", content=body, headers=headers
    )

    assert first.status_code == 200
    assert first.json()["queued"] is True
    assert second.status_code == 200
    assert second.json()["duplicate"] is True

    db = TestingSessionLocal()
    try:
        events = db.scalars(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "hepaid",
                SalaryProvisioningEvent.event_reference == event["id"],
            )
        ).all()
        outbox = db.scalars(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "hepaid.virtual_account_credit_received",
                OutboxEvent.deduplication_key == "hepaid:collection:evt_collection_001",
            )
        ).all()
        assert len(events) == 1
        assert len(outbox) == 1
        assert outbox[0].payload["event_fee_minor"] == 0
        assert "0123456789" not in str(outbox[0].payload)
    finally:
        db.close()


def test_hepaid_transfer_webhook_is_queued_without_trusting_status(
    client, monkeypatch
):
    secret = "whsec_test_webhook_secret"
    monkeypatch.setattr(settings, "hepaid_webhook_secret", SecretStr(secret))
    monkeypatch.setattr(
        settings, "hepaid_secret_key", SecretStr("hp_test_sk_unit_test_only")
    )
    event = {
        "id": "evt_transfer_001",
        "type": "transfer.succeeded",
        "createdAt": "2026-12-10T08:00:00+00:00",
        "mode": "Test",
        "data": {
            "transfer": {
                "reference": "payout_001",
                "status": "Succeeded",
                "amount": 50000,
                "currency": "NGN",
            }
        },
    }
    body = json.dumps(event, separators=(",", ":")).encode()
    headers = _signed_event_headers(
        body, event["id"], event["type"], secret
    )
    response = client.post(
        "/api/v1/webhooks/hepaid", content=body, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["queued"] is True

    db = TestingSessionLocal()
    try:
        record = db.scalar(
            select(PayoutProviderEvent).where(
                PayoutProviderEvent.provider == "hepaid",
                PayoutProviderEvent.provider_event_id == event["id"],
            )
        )
        queued = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.deduplication_key == "hepaid:webhook:evt_transfer_001"
            )
        )
        assert record is not None
        assert record.processing_status == "received"
        assert queued is not None
        assert queued.status.value == "pending"
    finally:
        db.close()


def test_collection_worker_fails_closed_without_balance_held_confirmation(
    monkeypatch,
):
    from app.workers.hepaid_events import run_hepaid_collection_worker_once

    monkeypatch.setattr(
        settings, "hepaid_balance_held_settlement_confirmed", False
    )
    with pytest.raises(RuntimeError, match="balance-held settlement is not confirmed"):
        run_hepaid_collection_worker_once(provider=object())



@pytest.mark.parametrize("fee", [None, -1, 1.5, "0", True])
def test_hepaid_virtual_account_credit_rejects_missing_or_invalid_fee(
    client, monkeypatch, fee
):
    secret = "whsec_test_webhook_secret"
    monkeypatch.setattr(settings, "hepaid_webhook_secret", SecretStr(secret))
    monkeypatch.setattr(
        settings, "hepaid_secret_key", SecretStr("hp_test_sk_unit_test_only")
    )
    event = {
        "id": "evt_collection_invalid_fee",
        "type": "virtual_account.credited",
        "createdAt": "2026-12-10T08:00:00+00:00",
        "mode": "Test",
        "data": {
            "transaction": {
                "reference": "salary_payment_invalid_fee",
                "status": "Succeeded",
                "amount": 125000,
                "amountPaid": 125000,
                "fee": fee,
                "currency": "NGN",
            },
            "virtualAccount": {
                "reference": "salary_account_001",
                "status": "Active",
            },
        },
    }
    body = json.dumps(event, separators=(",", ":")).encode()
    headers = _signed_event_headers(body, event["id"], event["type"], secret)
    response = client.post(
        "/api/v1/webhooks/hepaid", content=body, headers=headers
    )
    assert response.status_code == 400
