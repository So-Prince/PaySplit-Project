import hashlib
import hmac
import json

from sqlalchemy import select
from pydantic import SecretStr

from app.core.config import settings
from app.models.notification import Notification
from app.models.payout import OutboxEvent
from app.models.user import User
from app.models.verification import (
    IdentityType,
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)
from app.services.email_outbox import NOTIFICATION_EMAIL_EVENT
from tests.conftest import TestingSessionLocal


def _seed_pending_bvn():
    db = TestingSessionLocal()
    try:
        user = User(
            email="dojah-notification@example.com",
            password_hash="test-hash",
            first_name="KYC",
            last_name="Customer",
            is_email_verified=True,
            is_active=True,
        )
        db.add(user)
        db.flush()
        record = VerificationRecord(
            user_id=user.id,
            country_code="NG",
            identity_type=IdentityType.BVN,
            status=VerificationStatus.IN_PROGRESS,
            provider_name="dojah",
            provider_reference="dojah-session-notification-1",
            provider_customer_reference="dojah-customer-notification-1",
            liveness_required=True,
            liveness_status=LivenessStatus.IN_PROGRESS,
        )
        db.add(record)
        db.commit()
        return user.id, record.id
    finally:
        db.close()


def _signed_payload(payload):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    secret = "dojah-notification-test-secret"
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, signature


def test_final_dojah_approval_creates_in_app_and_mandatory_email(client, monkeypatch):
    user_id, record_id = _seed_pending_bvn()
    monkeypatch.setattr(settings, "dojah_webhook_secret", SecretStr("dojah-notification-test-secret"))
    monkeypatch.setattr(settings, "dojah_bvn_widget_id", "bvn-widget-notification-test")
    payload = {
        "reference_id": "dojah-session-notification-1",
        "verification_status": "Completed",
        "status": True,
        "id_type": "bvn",
        "widget_id": "bvn-widget-notification-test",
        "metadata": {"customer_id": "dojah-customer-notification-1"},
        "data": {"id": {"status": True}, "selfie": {"status": True}},
        "aml": {"status": True},
    }
    raw, signature = _signed_payload(payload)
    response = client.post(
        "/api/v1/webhooks/dojah",
        content=raw,
        headers={"x-dojah-signature": signature, "content-type": "application/json"},
    )
    assert response.status_code == 200
    assert response.json()["accepted"] is True

    db = TestingSessionLocal()
    try:
        record = db.get(VerificationRecord, record_id)
        assert record.status == VerificationStatus.APPROVED
        assert record.aml_status == "not_tested"
        notice = db.scalar(select(Notification).where(
            Notification.user_id == user_id,
            Notification.notification_type == "verification_result",
        ))
        assert notice is not None
        assert notice.data == {
            "verification_record_id": record_id,
            "status": "approved",
        }
        email = db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_type == NOTIFICATION_EMAIL_EVENT,
            OutboxEvent.aggregate_id == f"user:{user_id}",
            OutboxEvent.payload["template"].as_string() == "verification_result",
        ))
        assert email is not None
        assert email.payload["template"] == "verification_result"
        assert "bvn" not in str(email.payload).lower()
    finally:
        db.close()

    replay = client.post(
        "/api/v1/webhooks/dojah",
        content=raw,
        headers={"x-dojah-signature": signature, "content-type": "application/json"},
    )
    assert replay.status_code == 200
    assert replay.json()["duplicate"] is True



def test_sandbox_aml_false_does_not_block_successful_bvn_and_liveness(client, monkeypatch):
    _, record_id = _seed_pending_bvn()
    monkeypatch.setattr(settings, "dojah_env", "sandbox")
    monkeypatch.setattr(
        settings,
        "dojah_webhook_secret",
        SecretStr("dojah-notification-test-secret"),
    )
    monkeypatch.setattr(
        settings,
        "dojah_bvn_widget_id",
        "bvn-widget-notification-test",
    )
    payload = {
        "reference_id": "dojah-session-notification-1",
        "verification_status": "Completed",
        "status": True,
        "id_type": "bvn",
        "widget_id": "bvn-widget-notification-test",
        "data": {
            "id": {"status": True},
            "selfie": {"status": True},
        },
        "aml": {"status": False},
    }
    raw, signature = _signed_payload(payload)
    response = client.post(
        "/api/v1/webhooks/dojah",
        content=raw,
        headers={"x-dojah-signature": signature, "content-type": "application/json"},
    )
    assert response.status_code == 200

    db = TestingSessionLocal()
    try:
        record = db.get(VerificationRecord, record_id)
        assert record.status == VerificationStatus.APPROVED
        assert record.liveness_status == LivenessStatus.APPROVED
        assert record.aml_status == "not_tested"
        assert record.failure_reason_code is None
    finally:
        db.close()

def test_signed_dojah_event_is_not_rejected_for_optional_metadata_mismatch(client, monkeypatch):
    _, record_id = _seed_pending_bvn()
    monkeypatch.setattr(
        settings,
        "dojah_webhook_secret",
        SecretStr("dojah-notification-test-secret"),
    )
    payload = {
        "reference_id": "dojah-session-notification-1",
        "verification_status": "Pending",
        "status": True,
        "metadata": {"customer_id": "provider-transformed-customer-reference"},
    }
    raw, signature = _signed_payload(payload)

    response = client.post(
        "/api/v1/webhooks/dojah",
        content=raw,
        headers={
            "x-dojah-signature": signature,
            "content-type": "application/json",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"accepted": True, "duplicate": False}

    db = TestingSessionLocal()
    try:
        record = db.get(VerificationRecord, record_id)
        assert record.status == VerificationStatus.PENDING_REVIEW
        assert record.provider_status == "Pending"
    finally:
        db.close()


def test_completed_dojah_event_with_negative_aml_requires_manual_review_in_production(client, monkeypatch):
    _, record_id = _seed_pending_bvn()
    monkeypatch.setattr(settings, "dojah_env", "production")
    monkeypatch.setattr(
        settings,
        "dojah_webhook_secret",
        SecretStr("dojah-notification-test-secret"),
    )
    monkeypatch.setattr(
        settings,
        "dojah_bvn_widget_id",
        "bvn-widget-notification-test",
    )
    payload = {
        "reference_id": "dojah-session-notification-1",
        "verification_status": "Completed",
        "status": True,
        "id_type": "bvn",
        "widget_id": "bvn-widget-notification-test",
        "data": {
            "index": {"status": True},
            "countries": {"status": True},
            "government_data": {"status": True},
            "selfie": {"status": True},
        },
        "aml": {"status": False},
    }
    raw, signature = _signed_payload(payload)

    response = client.post(
        "/api/v1/webhooks/dojah",
        content=raw,
        headers={
            "x-dojah-signature": signature,
            "content-type": "application/json",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"accepted": True, "duplicate": False}

    db = TestingSessionLocal()
    try:
        record = db.get(VerificationRecord, record_id)
        assert record.status == VerificationStatus.PENDING_REVIEW
        assert record.liveness_status == LivenessStatus.PENDING_REVIEW
        assert record.failure_reason_code == "aml_screening_review_required"
        assert record.aml_status == "failed"
        assert record.provider_status == "Completed"
        notice = db.scalar(select(Notification).where(
            Notification.notification_type == "verification_result",
            Notification.data["verification_record_id"].as_integer() == record_id,
        ))
        assert notice is None
    finally:
        db.close()


def test_completed_dojah_event_without_explicit_aml_pass_stays_pending_in_production(client, monkeypatch):
    _, record_id = _seed_pending_bvn()
    monkeypatch.setattr(settings, "dojah_env", "production")
    monkeypatch.setattr(
        settings,
        "dojah_webhook_secret",
        SecretStr("dojah-notification-test-secret"),
    )
    monkeypatch.setattr(
        settings,
        "dojah_bvn_widget_id",
        "bvn-widget-notification-test",
    )
    payload = {
        "reference_id": "dojah-session-notification-1",
        "verification_status": "Completed",
        "status": True,
        "id_type": "bvn",
        "widget_id": "bvn-widget-notification-test",
        "data": {
            "id": {"status": True},
            "selfie": {"status": True},
        },
    }
    raw, signature = _signed_payload(payload)

    response = client.post(
        "/api/v1/webhooks/dojah",
        content=raw,
        headers={
            "x-dojah-signature": signature,
            "content-type": "application/json",
        },
    )

    assert response.status_code == 200

    db = TestingSessionLocal()
    try:
        record = db.get(VerificationRecord, record_id)
        assert record.status == VerificationStatus.PENDING_REVIEW
        assert record.failure_reason_code == "aml_screening_evidence_missing"
        assert record.aml_status == "not_tested"
    finally:
        db.close()

