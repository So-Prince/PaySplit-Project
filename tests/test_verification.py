import pytest


from app.core.security import (
    create_access_token,
    hash_password,
)

from app.models.user import User
from app.models.verification import (
    IdentityType,
    VerificationRecord,
    VerificationStatus,
)

from pydantic import SecretStr

from app.core.config import settings
from app.providers.ninja_identity import NinjaIdentityProvider
from tests.conftest import TestingSessionLocal, get_auth_email_token


@pytest.fixture(autouse=True)
def configure_ninja_test_provider(monkeypatch):
    monkeypatch.setattr(settings, "ninja_api_key", SecretStr("test-ninja-secret"))
    monkeypatch.setattr(
        NinjaIdentityProvider,
        "verify",
        lambda self, **kwargs: ("accept", "ninja-test-reference"),
    )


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

    access_token = login.json()["access_token"]

    return {
        "Authorization": f"Bearer {access_token}"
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


def test_verification_requires_authentication(client):

    response = client.get(
        "/api/v1/verification/me"
    )

    assert response.status_code == 401

    response = client.post(
        "/api/v1/verification/me",
        json={"identity_type": "bvn",
            "id_number": "77777777777"},
    )

    assert response.status_code == 401


def test_unverified_user_cannot_start_verification(client):

    db = TestingSessionLocal()

    try:
        user = User(
            first_name="Unverified",
            last_name="User",
            email="unverified-kyc@example.com",
            password_hash=hash_password("StrongPassword123!"),
            is_email_verified=False,
            is_active=True,
        )

        db.add(user)
        db.commit()
        db.refresh(user)

        access_token = create_access_token(user.id)

    finally:
        db.close()

    response = client.post(
        "/api/v1/verification/me",
        headers={
            "Authorization": f"Bearer {access_token}"
        },
        json={
            "identity_type": "bvn",
            "id_number": "77777777777"
        },
    )

    assert response.status_code == 403


def test_user_must_complete_profile_before_verification(
    client,
    caplog,
):

    headers = _register_and_login(
        client,
        caplog,
        "incomplete-kyc@example.com",
    )

    response = client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "bvn",
            "id_number": "77777777777"
        },
    )

    assert response.status_code == 403
    assert "complete your profile" in response.json()["detail"].lower()


def test_user_can_start_bvn_verification(
    client,
    caplog,
):

    headers = _register_and_login(
        client,
        caplog,
        "bvn-kyc@example.com",
    )

    _complete_profile(client, headers)

    response = client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "bvn",
            "id_number": "77777777777"
        },
    )

    assert response.status_code == 201

    data = response.json()

    assert data["verification"]["identity_type"] == "bvn"

    assert data["verification"]["status"] == "action_required"

    assert data["verification"]["country_code"] == "NG"

    assert data["verification"]["provider_name"] == "ninja"

    assert data["verification"]["provider_status"] == "accept"

    assert data["verification"]["submitted_at"] is not None
    assert data["verification"]["liveness_required"] is True
    assert data["verification"]["liveness_status"] == "not_started"


def test_user_can_start_nin_verification(
    client,
    caplog,
):

    headers = _register_and_login(
        client,
        caplog,
        "nin-kyc@example.com",
    )

    _complete_profile(client, headers)

    response = client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "nin",
            "id_number": "77777777777"
        },
    )

    assert response.status_code == 201

    assert response.json()["verification"]["identity_type"] == "nin"


def test_duplicate_active_verification_is_rejected(
    client,
    caplog,
):

    headers = _register_and_login(
        client,
        caplog,
        "duplicate-kyc@example.com",
    )

    _complete_profile(client, headers)

    first_response = client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "bvn",
            "id_number": "77777777777"
        },
    )

    assert first_response.status_code == 201

    second_response = client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "nin",
            "id_number": "77777777777"
        },
    )

    assert second_response.status_code == 409


def test_user_can_retrieve_verification_status(
    client,
    caplog,
):

    headers = _register_and_login(
        client,
        caplog,
        "status-kyc@example.com",
    )

    _complete_profile(client, headers)

    client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "bvn",
            "id_number": "77777777777"
        },
    )

    response = client.get(
        "/api/v1/verification/me",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["verification"] is not None

    assert data["verification"]["identity_type"] == "bvn"

    assert data["verification"]["status"] == "action_required"


def test_ninja_review_verdict_requires_manual_review(client, caplog, monkeypatch):
    monkeypatch.setattr(
        NinjaIdentityProvider,
        "verify",
        lambda self, **kwargs: ("review", "ninja-review-reference"),
    )
    headers = _register_and_login(
        client, caplog, "review-kyc@example.com"
    )
    _complete_profile(client, headers)

    response = client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "nin",
            "id_number": "77777777777",
        },
    )

    assert response.status_code == 201
    assert response.json()["verification"]["status"] == "pending_review"
    assert response.json()["verification"]["provider_status"] == "review"


def test_ninja_provider_timeout_is_not_treated_as_rejection(
    client, caplog, monkeypatch
):
    from app.providers.ninja_identity import NinjaProviderError

    def raise_provider_error(self, **kwargs):
        raise NinjaProviderError("provider unavailable")

    monkeypatch.setattr(
        NinjaIdentityProvider, "verify", raise_provider_error
    )
    headers = _register_and_login(
        client, caplog, "timeout-kyc@example.com"
    )
    _complete_profile(client, headers)

    response = client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "bvn",
            "id_number": "77777777777",
        },
    )

    assert response.status_code == 503
    db = TestingSessionLocal()
    try:
        record = (
            db.query(VerificationRecord)
            .filter(VerificationRecord.provider_name == "ninja")
            .one()
        )
        assert record.status == VerificationStatus.PENDING_REVIEW
        assert record.provider_status == "outcome_unknown"
        assert record.identity_reference is None
        assert "77777777777" not in str(record.__dict__)
    finally:
        db.close()


def test_verification_status_is_empty_for_new_user(
    client,
    caplog,
):

    headers = _register_and_login(
        client,
        caplog,
        "new-kyc@example.com",
    )

    response = client.get(
        "/api/v1/verification/me",
        headers=headers,
    )

    assert response.status_code == 200

    assert response.json()["verification"] is None


def test_only_bvn_or_nin_is_accepted(
    client,
    caplog,
):

    headers = _register_and_login(
        client,
        caplog,
        "invalid-identity@example.com",
    )

    _complete_profile(client, headers)

    response = client.post(
        "/api/v1/verification/me",
        headers=headers,
        json={
            "identity_type": "passport"
        },
    )

    assert response.status_code == 422