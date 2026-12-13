from datetime import datetime, timezone
import hashlib
import hmac
import json

import httpx
import pytest
from pydantic import SecretStr

from app.api.v1.endpoints.dojah_webhooks import verify_dojah_signature
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.models.user import User
from app.models.verification import (
    IdentityType,
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)
from app.providers.dojah_identity import DojahIdentityProvider, DojahProviderError
from tests.conftest import TestingSessionLocal


WEBHOOK_SECRET = "test-only-dojah-webhook-secret"
BVN_WIDGET = "test-bvn-widget"
NIN_WIDGET = "test-nin-widget"


@pytest.fixture(autouse=True)
def configure_dojah_webhook(monkeypatch):
    monkeypatch.setattr(settings, "dojah_webhook_secret", SecretStr(WEBHOOK_SECRET))
    monkeypatch.setattr(settings, "dojah_bvn_widget_id", BVN_WIDGET)
    monkeypatch.setattr(settings, "dojah_nin_widget_id", NIN_WIDGET)


def create_verification(identity_type="bvn"):
    db = TestingSessionLocal()
    try:
        user = User(
            first_name="Ada",
            last_name="Okafor",
            email=f"dojah-{identity_type}-{datetime.now(timezone.utc).timestamp()}@example.test",
            password_hash=hash_password("StrongPassword123!"),
            country_code="NG",
            phone_number="+2348031234567",
            profile_completed_at=datetime.now(timezone.utc),
            is_email_verified=True,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        record = VerificationRecord(
            user_id=user.id,
            country_code="NG",
            identity_type=IdentityType(identity_type),
            status=VerificationStatus.IN_PROGRESS,
            provider_name="dojah",
            provider_reference=f"DJ-TEST-{user.id:08d}",
            provider_customer_reference=f"paysplit-{user.id}-1",
            provider_status="hosted_link_created",
            liveness_required=True,
            liveness_status=LivenessStatus.IN_PROGRESS,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return user.id, record.provider_reference, record.provider_customer_reference
    finally:
        db.close()


def signed_webhook(client, event, *, secret=WEBHOOK_SECRET):
    raw = json.dumps(event, separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(
        "/api/v1/webhooks/dojah",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "x-dojah-signature": signature,
        },
    )


def make_event(reference, customer_reference, *, state="Completed", identity_type="bvn",
               top_level_status=True, government_status=True, selfie_status=True,
               include_government=True, include_selfie=True):
    identity_key = identity_type
    data = {}
    if include_government:
        data["id"] = {
            "status": government_status,
            "data": {
                identity_key: {"entity": {"first_name": "TEST", "last_name": "USER"}}
            },
        }
    if include_selfie:
        data["selfie"] = {
            "status": selfie_status,
            "data": {"liveness_score": 0.99},
        }
    return {
        "reference_id": reference,
        "verification_status": state,
        "status": top_level_status,
        "id_type": identity_type.upper(),
        "widget_id": BVN_WIDGET if identity_type == "bvn" else NIN_WIDGET,
        "metadata": {"customer_id": customer_reference},
        "data": data,
        "aml": {"status": True},
    }


def get_record_by_reference(reference):
    db = TestingSessionLocal()
    try:
        return db.query(VerificationRecord).filter_by(
            provider_name="dojah", provider_reference=reference
        ).one()
    finally:
        db.close()


def test_dojah_hmac_uses_exact_raw_body():
    raw = b'{"reference_id":"DJ-1"}'
    signature = hmac.new(WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()

    assert verify_dojah_signature(raw, signature, WEBHOOK_SECRET)
    assert not verify_dojah_signature(raw + b" ", signature, WEBHOOK_SECRET)
    assert not verify_dojah_signature(raw, signature, "wrong-secret")
    assert not verify_dojah_signature(raw, "", WEBHOOK_SECRET)


def test_dojah_bvn_sandbox_request_uses_raw_authorization():
    seen = {}

    def handler(request):
        seen["authorization"] = request.headers["Authorization"]
        seen["app_id"] = request.headers["AppId"]
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"entity": {"ucode": "DJ123", "reference_id": "DJ-REF-123456"}},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = DojahIdentityProvider(
            app_id="test-app",
            secret_key="test-secret",
            client=client,
        )
        result = provider.initiate_verification(
            widget_id=BVN_WIDGET,
            identity_type="bvn",
            first_name="Ada",
            last_name="Okafor",
            customer_reference="paysplit-1-2",
        )

    assert seen["authorization"] == "test-secret"
    assert seen["app_id"] == "test-app"
    assert seen["payload"]["type"] == "bvn_with_selfie"
    assert seen["payload"]["metadata"]["customer_id"] == "paysplit-1-2"
    assert result["sandbox"] is True


def test_dojah_provider_rejects_non_object_json_response():
    def handler(request):
        return httpx.Response(200, json=["unexpected", "list"])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = DojahIdentityProvider(
            app_id="test-app",
            secret_key="test-secret",
            client=client,
        )
        with pytest.raises(DojahProviderError):
            provider.initiate_verification(
                widget_id=BVN_WIDGET,
                identity_type="bvn",
                first_name="Ada",
                last_name="Okafor",
                customer_reference="paysplit-1-2",
            )


def test_dojah_nin_production_host_is_distinct():
    def handler(request):
        assert request.url.host == "api.dojah.io"
        return httpx.Response(
            200,
            json={"entity": {"ucode": "LIVE", "reference_id": "DJ-LIVE-123456"}},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = DojahIdentityProvider(
            app_id="test-app",
            secret_key="test-secret",
            base_url="https://api.dojah.io",
            client=client,
        )
        result = provider.initiate_verification(
            widget_id=NIN_WIDGET,
            identity_type="nin",
            first_name="Ada",
            last_name="Okafor",
            customer_reference="paysplit-1-3",
        )

    assert result["sandbox"] is False


def test_verification_status_is_user_scoped(client):
    user_id, reference, _ = create_verification()
    db = TestingSessionLocal()
    try:
        token = create_access_token(user_id)
    finally:
        db.close()

    response = client.get(
        "/api/v1/verification/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    verification = response.json()["verification"]
    assert verification["provider_name"] == "dojah"
    assert verification["identity_type"] == "bvn"
    # Provider references are internal correlation data, not part of the user API.
    assert "provider_reference" not in verification

    other_user_id, _, _ = create_verification("nin")
    other_token = create_access_token(other_user_id)
    other_response = client.get(
        "/api/v1/verification/me",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert other_response.status_code == 200
    assert other_response.json()["verification"]["id"] != verification["id"]


def test_invalid_dojah_webhook_signature_is_rejected(client):
    _, reference, customer = create_verification()
    event = make_event(reference, customer)
    raw = json.dumps(event).encode()

    response = client.post(
        "/api/v1/webhooks/dojah",
        content=raw,
        headers={"Content-Type": "application/json", "x-dojah-signature": "invalid"},
    )

    assert response.status_code == 401
    assert get_record_by_reference(reference).status == VerificationStatus.IN_PROGRESS


def test_dojah_webhook_rejects_unknown_reference(client):
    event = make_event("DJ-UNKNOWN-12345", "paysplit-unknown-1")

    response = signed_webhook(client, event)

    assert response.status_code == 404


@pytest.mark.parametrize(
    "mutation",
    ["widget_id", "identity_type"],
)
def test_dojah_webhook_rejects_mismatched_correlation(client, mutation):
    _, reference, customer = create_verification("bvn")
    event = make_event(reference, customer)

    if mutation == "widget_id":
        event["widget_id"] = "unpublished-or-wrong-widget"
    else:
        event["id_type"] = "NIN"

    response = signed_webhook(client, event)

    assert response.status_code == 409
    assert get_record_by_reference(reference).status == VerificationStatus.IN_PROGRESS


def test_dojah_failed_event_rejects_and_keeps_financial_access_blocked(client):
    user_id, reference, customer = create_verification()
    response = signed_webhook(
        client,
        make_event(reference, customer, state="Failed"),
    )

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.REJECTED
    assert record.liveness_status == LivenessStatus.REJECTED

    token = create_access_token(user_id)
    onboarding = client.get(
        "/api/v1/onboarding/status",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert onboarding.status_code == 200
    assert onboarding.json()["financial_access"]["restricted_operations_allowed"] is False


def test_dojah_pending_event_keeps_financial_access_blocked(client):
    user_id, reference, customer = create_verification()
    response = signed_webhook(
        client,
        make_event(reference, customer, state="Pending"),
    )

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.PENDING_REVIEW
    assert record.liveness_status == LivenessStatus.PENDING_REVIEW

    token = create_access_token(user_id)
    onboarding = client.get(
        "/api/v1/onboarding/status",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert onboarding.status_code == 200
    assert onboarding.json()["financial_access"]["restricted_operations_allowed"] is False


def test_dojah_completed_with_missing_selfie_does_not_approve(client):
    user_id, reference, customer = create_verification()
    response = signed_webhook(
        client,
        make_event(reference, customer, include_selfie=False),
    )

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.PENDING_REVIEW
    assert record.liveness_status == LivenessStatus.PENDING_REVIEW

    token = create_access_token(user_id)
    onboarding = client.get(
        "/api/v1/onboarding/status",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert onboarding.status_code == 200
    assert onboarding.json()["financial_access"]["restricted_operations_allowed"] is False


def test_dojah_webhook_accepts_payload_without_optional_widget_id(client):
    _, reference, customer = create_verification()
    event = make_event(reference, customer)
    event.pop("widget_id")

    response = signed_webhook(client, event)

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.APPROVED
    assert record.liveness_status == LivenessStatus.APPROVED


def test_dojah_webhook_accepts_documented_minimal_event_without_optional_context(client):
    _, reference, _ = create_verification()
    event = make_event(reference, "unused")
    event.pop("metadata")
    event.pop("widget_id")
    event.pop("id_type")

    response = signed_webhook(client, event)

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.APPROVED
    assert record.liveness_status == LivenessStatus.APPROVED


def test_dojah_completed_with_failed_configured_step_does_not_approve(client):
    _, reference, customer = create_verification()
    event = make_event(reference, customer)
    event["data"]["address"] = {"status": False}

    response = signed_webhook(client, event)

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status != VerificationStatus.APPROVED
    assert record.liveness_status != LivenessStatus.APPROVED


def test_dojah_completed_with_failed_selfie_does_not_approve(client):
    _, reference, customer = create_verification()
    response = signed_webhook(
        client,
        make_event(reference, customer, selfie_status=False),
    )

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.REJECTED
    assert record.liveness_status == LivenessStatus.REJECTED


def test_dojah_sandbox_completed_with_failed_aml_records_not_tested_and_approves_core_checks(client):
    _, reference, customer = create_verification()
    event = make_event(reference, customer)
    event["aml"] = {"status": False}

    response = signed_webhook(client, event)

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.APPROVED
    assert record.liveness_status == LivenessStatus.APPROVED
    assert record.aml_status == "not_tested"


def test_dojah_completed_with_failed_aml_does_not_approve_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "dojah_env", "production")
    _, reference, customer = create_verification()
    event = make_event(reference, customer)
    event["aml"] = {"status": False}
    response = signed_webhook(client, event)
    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.PENDING_REVIEW
    assert record.aml_status == "failed"
    assert record.failure_reason_code == "aml_screening_review_required"


def test_dojah_completed_with_failed_government_check_does_not_approve(client):
    _, reference, customer = create_verification()
    response = signed_webhook(
        client,
        make_event(reference, customer, government_status=False),
    )

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.PENDING_REVIEW
    assert record.liveness_status == LivenessStatus.PENDING_REVIEW


def test_dojah_completed_with_top_level_failure_does_not_approve(client):
    _, reference, customer = create_verification()
    response = signed_webhook(
        client,
        make_event(reference, customer, top_level_status=False),
    )

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status != VerificationStatus.APPROVED
    assert record.liveness_status != LivenessStatus.APPROVED


def test_dojah_out_of_order_ongoing_event_cannot_regress_pending_status(client):
    _, reference, customer = create_verification()

    pending = signed_webhook(
        client,
        make_event(reference, customer, state="Pending"),
    )
    late_ongoing = signed_webhook(
        client,
        make_event(reference, customer, state="Ongoing"),
    )

    assert pending.status_code == 200
    assert late_ongoing.status_code == 200
    assert late_ongoing.json()["stale"] is True

    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.PENDING_REVIEW
    assert record.liveness_status == LivenessStatus.PENDING_REVIEW


def test_dojah_duplicate_webhook_is_idempotent(client):
    _, reference, customer = create_verification()
    event = make_event(reference, customer, state="Failed")

    first = signed_webhook(client, event)
    duplicate = signed_webhook(client, event)

    assert first.status_code == 200
    assert first.json()["duplicate"] is False
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert get_record_by_reference(reference).status == VerificationStatus.REJECTED


def test_dojah_approved_event_requires_all_checks_to_succeed(client):
    _, reference, customer = create_verification("nin")
    event = make_event(reference, customer, identity_type="nin")

    response = signed_webhook(client, event)

    assert response.status_code == 200
    record = get_record_by_reference(reference)
    assert record.status == VerificationStatus.APPROVED
    assert record.liveness_status == LivenessStatus.APPROVED

def test_dojah_sdk_session_returns_public_config_and_persists_correlation(client, monkeypatch):
    db = TestingSessionLocal()
    try:
        user = User(
            first_name="Grace",
            last_name="Test",
            email="dojah-sdk-session@example.test",
            password_hash=hash_password("StrongPassword123!"),
            country_code="NG",
            phone_number="+2348031234567",
            profile_completed_at=datetime.now(timezone.utc),
            is_email_verified=True,
            is_active=True,
        )
        db.add(user)
        db.commit()
        user_id = user.id
        token = create_access_token(user_id)
    finally:
        db.close()

    monkeypatch.setattr(settings, "dojah_app_id", "test-app")
    monkeypatch.setattr(settings, "dojah_public_key", "test-public-key")
    monkeypatch.setattr(settings, "dojah_bvn_widget_id", BVN_WIDGET)
    monkeypatch.setattr(settings, "dojah_env", "sandbox")

    response = client.post(
        "/api/v1/verification/sdk-session?identity_type=bvn",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["app_id"] == "test-app"
    assert body["public_key"] == "test-public-key"
    assert body["widget_id"] == BVN_WIDGET
    assert len(body["reference_id"]) >= 32
    assert body["verification_url"] == (
        "https://identity.dojah.io/?widget_id="
        f"{BVN_WIDGET}&reference_id={body['reference_id']}"
    )
    assert body["metadata"] == {"customer_id": body["reference_id"]}
    assert body["sandbox"] is True
    assert "secret" not in body
    assert body["email"] == "dojah-sdk-session@example.test"

    record = get_record_by_reference(body["reference_id"])
    assert record.provider_customer_reference == body["reference_id"]
    assert record.provider_status == "sdk_session_issued"
    assert record.status == VerificationStatus.NOT_STARTED
    assert record.liveness_status == LivenessStatus.NOT_STARTED


def test_dojah_sdk_session_requires_public_key(client, monkeypatch):
    db = TestingSessionLocal()
    try:
        user = User(
            first_name="Grace",
            last_name="Test",
            email="dojah-sdk-no-public-key@example.test",
            password_hash=hash_password("StrongPassword123!"),
            country_code="NG",
            phone_number="+2348031234567",
            profile_completed_at=datetime.now(timezone.utc),
            is_email_verified=True,
            is_active=True,
        )
        db.add(user)
        db.commit()
        token = create_access_token(user.id)
    finally:
        db.close()

    monkeypatch.setattr(settings, "dojah_app_id", "test-app")
    monkeypatch.setattr(settings, "dojah_public_key", None)
    monkeypatch.setattr(settings, "dojah_bvn_widget_id", BVN_WIDGET)

    response = client.post(
        "/api/v1/verification/sdk-session?identity_type=bvn",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 503
