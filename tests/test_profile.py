import re

from sqlalchemy import select

from app.core.security import create_access_token, hash_password
from app.models.user import User
from tests.conftest import TestingSessionLocal


def _token_from_logs(log_text: str) -> str:
    match = re.search(
        r"DEVELOPMENT EMAIL VERIFICATION: recipient=.*? token=(\S+)",
        log_text,
    )
    assert match is not None
    return match.group(1)


def _register_and_login(client, caplog, email: str):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "Ada",
            "last_name": "Okafor",
            "email": email,
            "password": "StrongPassword123!",
            "confirm_password": "StrongPassword123!",
        },
    )
    assert response.status_code == 201

    token = _token_from_logs(caplog.text)

    verified = client.post(
        "/api/v1/auth/verify-email",
        json={"token": token},
    )
    assert verified.status_code == 200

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


def test_profile_requires_authentication(client):
    response = client.get("/api/v1/users/me/profile")
    assert response.status_code == 401


def test_unverified_user_cannot_complete_profile(client):
    """
    An authenticated but unverified user must not be allowed
    to complete profile setup.
    """

    db = TestingSessionLocal()

    try:
        user = User(
            first_name="Unverified",
            last_name="User",
            email="unverified@example.com",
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

    response = client.put(
        "/api/v1/users/me/profile",
        headers={
            "Authorization": f"Bearer {access_token}"
        },
        json={
            "country_code": "NG",
            "phone_number": "08031234567",
        },
    )

    assert response.status_code == 403
    assert "verify your email" in response.json()["detail"].lower()


def test_user_can_complete_profile(client, caplog):
    headers = _register_and_login(
        client,
        caplog,
        "profile@example.com",
    )

    status_before = client.get(
        "/api/v1/users/me/profile/status",
        headers=headers,
    )

    assert status_before.status_code == 200
    assert status_before.json()["profile_completed"] is False
    assert "country_code" in status_before.json()["missing_fields"]

    update = client.put(
        "/api/v1/users/me/profile",
        headers=headers,
        json={
            "country_code": "NG",
            "phone_number": "08031234567",
        },
    )

    assert update.status_code == 200
    assert update.json()["country_code"] == "NG"
    assert update.json()["phone_number"].startswith("+234")

    status_after = client.get(
        "/api/v1/users/me/profile/status",
        headers=headers,
    )

    assert status_after.status_code == 200
    assert status_after.json()["profile_completed"] is True

    db = TestingSessionLocal()

    try:
        user = db.scalar(
            select(User).where(User.email == "profile@example.com")
        )

        assert user is not None
        assert user.phone_number.startswith("+234")
        assert user.profile_completed_at is not None

    finally:
        db.close()


def test_invalid_phone_number_is_rejected(client, caplog):
    headers = _register_and_login(
        client,
        caplog,
        "badphone@example.com",
    )

    response = client.put(
        "/api/v1/users/me/profile",
        headers=headers,
        json={
            "country_code": "NG",
            "phone_number": "123",
        },
    )

    assert response.status_code == 422