from app.core.security import create_access_token, hash_password
from app.models.user import User
from app.models.verification import (
    IdentityType,
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)
from tests.conftest import TestingSessionLocal, get_auth_email_token
from app.providers.dojah_identity import DojahIdentityProvider
from pydantic import SecretStr
from app.core.config import settings


def _register_and_login(client, caplog, email):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "Ada",
            "last_name": "Okafor",
            "email": email,
            "password": "StrongPassword123!",
            "confirm_password": "StrongPassword123!",
        },
    )

    assert registration.status_code == 201

    verification_token = get_auth_email_token(email, "email_verification")

    verification = client.post(
        "/api/v1/auth/verify-email",
        json={"token": verification_token},
    )

    assert verification.status_code == 200

    login = client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": "StrongPassword123!",
        },
    )

    assert login.status_code == 200

    return {
        "Authorization": f"Bearer {login.json()['access_token']}"
    }


def _complete_profile(client, headers):
    response = client.put(
        "/api/v1/users/me/profile",
        headers=headers,
        json={
            "country_code": "NG",
            "phone_number": "08031234567",
        },
    )

    assert response.status_code == 200


def _create_user(
    *,
    email,
    is_email_verified=True,
    is_active=True,
    profile_completed=True,
):
    db = TestingSessionLocal()

    try:
        user = User(
            first_name="Ada" if profile_completed else None,
            last_name="Okafor" if profile_completed else None,
            country_code="NG" if profile_completed else None,
            phone_number="+2348031234567" if profile_completed else None,
            profile_completed_at=None,
            email=email,
            password_hash=hash_password("StrongPassword123!"),
            is_email_verified=is_email_verified,
            is_active=is_active,
        )

        if profile_completed:
            from datetime import datetime, timezone
            user.profile_completed_at = datetime.now(timezone.utc)

        db.add(user)
        db.commit()
        db.refresh(user)

        token = create_access_token(user.id)

        return user.id, {
            "Authorization": f"Bearer {token}"
        }

    finally:
        db.close()


def _create_legacy_ninja_verification(user_id):
    db = TestingSessionLocal()
    try:
        verification = VerificationRecord(
            user_id=user_id,
            country_code="NG",
            identity_type=IdentityType.BVN,
            status=VerificationStatus.PENDING_REVIEW,
            provider_name="ninja",
            provider_status="legacy_pending_review",
            liveness_required=True,
            liveness_status=LivenessStatus.PENDING_REVIEW,
        )
        db.add(verification)
        db.commit()
    finally:
        db.close()


def _create_approved_verification(user_id, liveness_required=False):
    db = TestingSessionLocal()

    try:
        verification = VerificationRecord(
            user_id=user_id,
            country_code="NG",
            identity_type=IdentityType.BVN,
            provider_name="dojah",
            status=VerificationStatus.APPROVED,
            liveness_required=liveness_required,
            liveness_status=(
                LivenessStatus.NOT_STARTED
                if liveness_required
                else LivenessStatus.NOT_REQUIRED
            ),
        )

        db.add(verification)
        db.commit()

    finally:
        db.close()


def test_onboarding_status_requires_authentication(client):
    response = client.get("/api/v1/onboarding/status")

    assert response.status_code == 401


def test_new_user_onboarding_status(client, caplog):
    headers = _register_and_login(
        client,
        caplog,
        "onboarding-new@example.com",
    )

    response = client.get(
        "/api/v1/onboarding/status",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["account_active"] is True
    assert data["email_verified"] is True

    assert data["profile"]["completed"] is False
    assert "country_code" in data["profile"]["missing_fields"]

    assert data["identity_verification"]["started"] is False

    assert data["financial_access"]["configuration_allowed"] is True
    assert data["financial_access"]["restricted_operations_allowed"] is False
    assert data["financial_access"]["restriction_code"] == "kyc_required"

    assert data["salary_account"]["status"] == "not_integrated"
    assert data["salary_account"]["provisionable"] is False

    assert data["onboarding_status"] == "profile_completion_required"


def test_onboarding_status_after_profile_completion(client, caplog):
    headers = _register_and_login(
        client,
        caplog,
        "onboarding-profile@example.com",
    )

    _complete_profile(client, headers)

    response = client.get(
        "/api/v1/onboarding/status",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["profile"]["completed"] is True
    assert data["profile"]["missing_fields"] == []

    assert data["identity_verification"]["started"] is False
    assert data["onboarding_status"] == "identity_verification_not_started"


def test_onboarding_status_after_kyc_is_started(
    client,
    caplog,
    monkeypatch,
):
    monkeypatch.setattr(settings, "dojah_app_id", "test-dojah-app")
    monkeypatch.setattr(settings, "dojah_secret_key", SecretStr("test-dojah-secret"))
    monkeypatch.setattr(settings, "dojah_webhook_secret", SecretStr("test-dojah-webhook"))
    monkeypatch.setattr(settings, "dojah_bvn_widget_id", "test-bvn-widget")
    monkeypatch.setattr(settings, "dojah_nin_widget_id", "test-nin-widget")
    monkeypatch.setattr(settings, "dojah_base_url", "https://sandbox.dojah.io")
    monkeypatch.setattr(
        DojahIdentityProvider,
        "initiate_verification",
        lambda self, **kwargs: {
            "reference_id": "DJ-ONBOARD-123456",
            "url": "https://identity.dojah.io/verify/DJTEST",
            "sandbox": True,
        },
    )

    headers = _register_and_login(
        client,
        caplog,
        "onboarding-kyc@example.com",
    )

    _complete_profile(client, headers)

    start_response = client.post(
        "/api/v1/verification/hosted-link?identity_type=bvn",
        headers=headers,
    )

    assert start_response.status_code == 201

    response = client.get(
        "/api/v1/onboarding/status",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["identity_verification"]["started"] is True
    assert data["identity_verification"]["identity_type"] == "bvn"
    assert data["identity_verification"]["status"] == "in_progress"

    assert data["financial_access"]["restricted_operations_allowed"] is False
    assert data["financial_access"]["restriction_code"] == "kyc_approval_required"

    assert data["onboarding_status"] == "identity_verification_in_progress"


def test_legacy_ninja_record_is_preserved_but_does_not_block_dojah_migration(
    client,
    monkeypatch,
):
    monkeypatch.setattr(settings, "dojah_app_id", "test-dojah-app")
    monkeypatch.setattr(settings, "dojah_secret_key", SecretStr("test-dojah-secret"))
    monkeypatch.setattr(
        settings, "dojah_webhook_secret", SecretStr("test-dojah-webhook")
    )
    monkeypatch.setattr(settings, "dojah_bvn_widget_id", "test-bvn-widget")
    monkeypatch.setattr(settings, "dojah_nin_widget_id", "test-nin-widget")
    monkeypatch.setattr(settings, "dojah_base_url", "https://sandbox.dojah.io")
    monkeypatch.setattr(
        DojahIdentityProvider,
        "initiate_verification",
        lambda self, **kwargs: {
            "reference_id": "DJ-LEGACY-MIGRATION-123",
            "url": "https://identity.dojah.io/verify/DJTEST",
            "sandbox": True,
        },
    )

    user_id, headers = _create_user(
        email="onboarding-legacy-ninja@example.com",
    )
    _create_legacy_ninja_verification(user_id)

    previous_status = client.get(
        "/api/v1/verification/me",
        headers=headers,
    )
    assert previous_status.status_code == 200
    assert previous_status.json()["verification"] is None

    onboarding_before = client.get(
        "/api/v1/onboarding/status",
        headers=headers,
    )
    assert onboarding_before.status_code == 200
    assert onboarding_before.json()["identity_verification"]["started"] is False
    assert onboarding_before.json()["financial_access"]["restricted_operations_allowed"] is False

    start_response = client.post(
        "/api/v1/verification/hosted-link?identity_type=bvn",
        headers=headers,
    )
    assert start_response.status_code == 201
    assert start_response.json()["verification"]["provider_name"] == "dojah"

    db = TestingSessionLocal()
    try:
        legacy = (
            db.query(VerificationRecord)
            .filter_by(user_id=user_id, provider_name="ninja")
            .one()
        )
        current = (
            db.query(VerificationRecord)
            .filter_by(user_id=user_id, provider_name="dojah")
            .one()
        )
        assert legacy.status == VerificationStatus.PENDING_REVIEW
        assert current.status == VerificationStatus.IN_PROGRESS
    finally:
        db.close()


def test_approved_kyc_does_not_claim_salary_account_is_provisioned(client):
    user_id, headers = _create_user(
        email="onboarding-approved@example.com",
    )

    _create_approved_verification(user_id)

    response = client.get(
        "/api/v1/onboarding/status",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["financial_access"]["restricted_operations_allowed"] is True

    assert data["onboarding_status"] == "kyc_approved_salary_account_pending"

    assert data["salary_account"]["status"] == "not_integrated"
    assert data["salary_account"]["provisionable"] is False


def test_mandatory_liveness_blocks_restricted_operations(client):
    user_id, headers = _create_user(
        email="onboarding-liveness@example.com",
    )

    _create_approved_verification(
        user_id,
        liveness_required=True,
    )

    response = client.get(
        "/api/v1/onboarding/status",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["identity_verification"]["status"] == "approved"
    assert data["identity_verification"]["liveness_required"] is True
    assert data["identity_verification"]["liveness_status"] == "not_started"

    assert data["financial_access"]["restricted_operations_allowed"] is False
    assert data["financial_access"]["restriction_code"] == "liveness_approval_required"

    assert data["onboarding_status"] == "liveness_verification_pending"