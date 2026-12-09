from sqlalchemy import select

from app.core.encryption import decrypt_auth_email_token
from app.models.payout import OutboxEvent
from app.models.user import User
from app.models.auth import RefreshSession
from tests.conftest import TestingSessionLocal


def extract_token_from_logs(log_text: str, token_type: str) -> str:
    # Compatibility helper name; tokens are encrypted in the DB outbox,
    # never emitted to application logs.
    purpose = "email_verification" if token_type == "verification" else "password_reset"
    db = TestingSessionLocal()
    try:
        event = db.scalar(
            select(OutboxEvent)
            .where(OutboxEvent.event_type == "auth.email_requested")
            .order_by(OutboxEvent.id.desc())
            .limit(1)
        )
        assert event is not None
        assert event.payload["purpose"] == purpose
        return decrypt_auth_email_token(event.payload["encrypted_token"])
    finally:
        db.close()


def registration_payload(email: str) -> dict:
    return {
        "first_name": "Prince",
        "last_name": "Solomon",
        "email": email,
        "password": "StrongPassword123!",
        "confirm_password": "StrongPassword123!",
    }


def test_registration_verification_and_login(client, caplog):
    registration_response = client.post(
        "/api/v1/auth/register",
        json=registration_payload("prince@example.com"),
    )
    assert registration_response.status_code == 201

    token = extract_token_from_logs(caplog.text, "verification")
    assert token not in caplog.text

    db = TestingSessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == "prince@example.com"))
        assert user is not None
        assert user.is_email_verified is False
        assert user.first_name == "Prince"
        assert user.last_name == "Solomon"
        assert user.password_hash != "StrongPassword123!"
    finally:
        db.close()

    unverified_login = client.post(
        "/api/v1/auth/login",
        json={
            "email": "prince@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert unverified_login.status_code == 403

    verification_response = client.post(
        "/api/v1/auth/verify-email",
        json={"token": token},
    )
    assert verification_response.status_code == 200

    second_verification = client.post(
        "/api/v1/auth/verify-email",
        json={"token": token},
    )
    assert second_verification.status_code == 400

    login_response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "prince@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert login_response.status_code == 200

    data = login_response.json()
    assert data["access_token"]
    assert data["refresh_token"]
    assert data["token_type"] == "bearer"
    assert data["user"]["first_name"] == "Prince"

    me_response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert me_response.status_code == 200
    assert me_response.json()["email"] == "prince@example.com"


def test_refresh_rotation_and_logout(client, caplog):
    client.post(
        "/api/v1/auth/register",
        json=registration_payload("refresh@example.com"),
    )
    verification_token = extract_token_from_logs(caplog.text, "verification")

    client.post("/api/v1/auth/verify-email", json={"token": verification_token})

    login_response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "refresh@example.com",
            "password": "StrongPassword123!",
        },
    )
    original_refresh_token = login_response.json()["refresh_token"]

    refresh_response = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": original_refresh_token},
    )
    assert refresh_response.status_code == 200

    new_refresh_token = refresh_response.json()["refresh_token"]
    assert new_refresh_token != original_refresh_token

    old_refresh_response = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": original_refresh_token},
    )
    assert old_refresh_response.status_code == 401

    logout_response = client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": new_refresh_token},
    )
    assert logout_response.status_code == 200

    db = TestingSessionLocal()
    try:
        active_sessions = db.scalars(
            select(RefreshSession).where(RefreshSession.revoked_at.is_(None))
        ).all()
        assert len(active_sessions) == 0
    finally:
        db.close()


def test_duplicate_registration_is_rejected(client):
    payload = registration_payload("duplicate@example.com")
    first_response = client.post("/api/v1/auth/register", json=payload)
    second_response = client.post("/api/v1/auth/register", json=payload)
    assert first_response.status_code == 201
    assert second_response.status_code == 409


def test_invalid_login_is_rejected(client):
    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "unknown@example.com",
            "password": "WrongPassword123!",
        },
    )
    assert response.status_code == 401


def test_registration_requires_matching_password_confirmation(client):
    payload = registration_payload("mismatch@example.com")
    payload["confirm_password"] = "DifferentPassword123!"
    response = client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 422


def test_registration_requires_names(client):
    payload = {
        "email": "noname@example.com",
        "password": "StrongPassword123!",
        "confirm_password": "StrongPassword123!",
    }
    response = client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 422
