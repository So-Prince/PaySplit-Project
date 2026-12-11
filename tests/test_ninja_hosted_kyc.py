import hashlib
import hmac
import json

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.models.user import User
from app.models.verification import IdentityType, LivenessStatus, VerificationRecord, VerificationStatus
from app.providers.ninja_identity import NinjaIdentityProvider
from pydantic import SecretStr
from tests.conftest import TestingSessionLocal


def _user_headers():
    db = TestingSessionLocal()
    try:
        user = User(
            first_name="James",
            last_name="Bond",
            email="ninja-hosted-kyc@example.com",
            password_hash=hash_password("StrongPassword123!"),
            country_code="NG",
            phone_number="+2348031234567",
            profile_completed_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
            is_email_verified=True,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id, {"Authorization": f"Bearer {create_access_token(user.id)}"}
    finally:
        db.close()


def test_hosted_link_creates_correlated_pending_kyc(client, monkeypatch):
    monkeypatch.setattr(settings, "ninja_api_key", SecretStr("test-ninja-secret"))
    monkeypatch.setattr(settings, "ninja_nin_flow_id", "vf_test_nin")
    monkeypatch.setattr(settings, "ninja_nin_webhook_secret", SecretStr("nin-flow-secret"))
    monkeypatch.setattr(
        NinjaIdentityProvider,
        "create_hosted_link",
        lambda self, **kwargs: {
            "verification_id": "vs_test123",
            "url": "https://www.ninja.ng/kyc/?t=test",
            "expires_at": None,
            "sandbox": True,
        },
    )
    user_id, headers = _user_headers()
    response = client.post("/api/v1/verification/hosted-link?identity_type=nin", headers=headers)
    assert response.status_code == 201
    body = response.json()
    assert body["verification"]["status"] == "in_progress"
    assert body["verification"]["liveness_required"] is True
    assert body["verification"]["liveness_status"] == "in_progress"
    assert body["verification_url"].startswith("https://www.ninja.ng/")
    db = TestingSessionLocal()
    try:
        record = db.query(VerificationRecord).filter_by(user_id=user_id).one()
        assert record.provider_reference == "vs_test123"
        assert record.provider_customer_reference == f"ps-{user_id}-{record.id}"
        assert record.identity_reference is None
    finally:
        db.close()


def test_ninja_webhook_approves_only_after_verified_hosted_outcome(client, monkeypatch):
    monkeypatch.setattr(settings, "ninja_nin_flow_id", "vf_test_nin")
    monkeypatch.setattr(settings, "ninja_nin_webhook_secret", SecretStr("nin-flow-secret"))
    db = TestingSessionLocal()
    try:
        user = User(
            first_name="James", last_name="Bond", email="ninja-webhook@example.com",
            password_hash=hash_password("StrongPassword123!"), country_code="NG",
            phone_number="+2348031234567", is_email_verified=True, is_active=True,
        )
        db.add(user)
        db.flush()
        record = VerificationRecord(
            user_id=user.id, country_code="NG", identity_type=IdentityType.NIN,
            status=VerificationStatus.IN_PROGRESS, provider_name="ninja",
            provider_reference="vs_hook123", provider_customer_reference=f"ps-{user.id}-1",
            liveness_required=True, liveness_status=LivenessStatus.IN_PROGRESS,
        )
        db.add(record)
        db.commit()
        customer_ref = record.provider_customer_reference
    finally:
        db.close()

    payload = {
        "event": "verification.completed", "event_id": "evt_hook123",
        "data": {
            "verification_id": "vs_hook123", "flow_id": "vf_test_nin",
            "customer_ref": customer_ref, "outcome": "verified",
            "id_type": "nin", "sandbox": True,
        },
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = "hmac-sha256=" + hmac.new(
        b"nin-flow-secret", raw, hashlib.sha256
    ).hexdigest()
    response = client.post(
        "/api/v1/webhooks/ninja",
        content=raw,
        headers={"X-Ninja-Signature": signature, "Content-Type": "application/json"},
    )
    assert response.status_code == 202
    db = TestingSessionLocal()
    try:
        saved = db.query(VerificationRecord).filter_by(provider_reference="vs_hook123").one()
        assert saved.status == VerificationStatus.APPROVED
        assert saved.liveness_status == LivenessStatus.APPROVED
        assert saved.provider_event_id == "evt_hook123"
    finally:
        db.close()


def test_ninja_webhook_rejects_invalid_signature(client, monkeypatch):
    monkeypatch.setattr(settings, "ninja_nin_flow_id", "vf_test_nin")
    monkeypatch.setattr(settings, "ninja_nin_webhook_secret", SecretStr("nin-flow-secret"))
    payload = {
        "event": "verification.completed", "event_id": "evt_bad",
        "data": {"flow_id": "vf_test_nin", "verification_id": "vs_bad",
                 "customer_ref": "ps-1-1", "outcome": "verified"},
    }
    response = client.post(
        "/api/v1/webhooks/ninja",
        json=payload,
        headers={"X-Ninja-Signature": "hmac-sha256=bad"},
    )
    assert response.status_code == 401
