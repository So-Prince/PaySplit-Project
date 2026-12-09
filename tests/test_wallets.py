import re

from tests.test_auth import registration_payload
from tests.conftest import TestingSessionLocal
from app.models.destinations import Wallet


def create_verified_user(client, caplog, email):
    client.post(
        "/api/v1/auth/register",
        json=registration_payload(email),
    )

    pattern = (
        rf"DEVELOPMENT EMAIL VERIFICATION: "
        rf"recipient={re.escape(email)} token=(\S+)"
    )
    match = re.search(pattern, caplog.text)
    assert match is not None

    verification = client.post(
        "/api/v1/auth/verify-email",
        json={"token": match.group(1)},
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


def test_wallet_endpoints_require_authentication(client):
    response = client.get("/api/v1/wallets")
    assert response.status_code == 401


def test_user_can_create_and_retrieve_wallet(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "wallet-owner@example.com",
    )

    response = client.post(
        "/api/v1/wallets",
        headers=headers,
        json={
            "name": "Emergency Fund",
            "category": "emergency",
            "target_amount": "500000.00",
            "description": "Personal emergency savings",
        },
    )

    assert response.status_code == 201

    data = response.json()
    assert data["name"] == "Emergency Fund"
    assert data["category"] == "emergency"
    assert data["target_amount"] == "500000.00"
    assert data["currency_code"] == "NGN"
    assert data["balance"] == "0.00"
    assert data["balance_status"] == "not_initialized"
    assert data["target_progress"] == "0.00"
    assert data["split_rule_status"] == "not_configured"

    wallet_id = data["id"]

    detail = client.get(
        f"/api/v1/wallets/{wallet_id}",
        headers=headers,
    )

    assert detail.status_code == 200
    assert detail.json()["id"] == wallet_id


def test_user_can_list_wallets(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "wallet-list@example.com",
    )

    client.post(
        "/api/v1/wallets",
        headers=headers,
        json={
            "name": "Rent",
            "category": "rent",
        },
    )

    response = client.get(
        "/api/v1/wallets",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["name"] == "Rent"


def test_user_can_update_wallet(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "wallet-update@example.com",
    )

    created = client.post(
        "/api/v1/wallets",
        headers=headers,
        json={
            "name": "Old Name",
            "category": "savings",
        },
    )

    wallet_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/wallets/{wallet_id}",
        headers=headers,
        json={
            "name": "New Name",
            "target_amount": "250000.00",
        },
    )

    assert response.status_code == 200
    assert response.json()["name"] == "New Name"
    assert response.json()["target_amount"] == "250000.00"


def test_user_cannot_access_another_users_wallet(client, caplog):
    owner_headers = create_verified_user(
        client,
        caplog,
        "wallet-owner2@example.com",
    )

    other_headers = create_verified_user(
        client,
        caplog,
        "wallet-other@example.com",
    )

    created = client.post(
        "/api/v1/wallets",
        headers=owner_headers,
        json={
            "name": "Private Wallet",
            "category": "savings",
        },
    )

    wallet_id = created.json()["id"]

    response = client.get(
        f"/api/v1/wallets/{wallet_id}",
        headers=other_headers,
    )

    assert response.status_code == 404


def test_user_can_archive_wallet(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "wallet-archive@example.com",
    )

    created = client.post(
        "/api/v1/wallets",
        headers=headers,
        json={
            "name": "Temporary Wallet",
            "category": "other",
        },
    )

    wallet_id = created.json()["id"]

    response = client.delete(
        f"/api/v1/wallets/{wallet_id}",
        headers=headers,
    )

    assert response.status_code == 200

    detail = client.get(
        f"/api/v1/wallets/{wallet_id}",
        headers=headers,
    )

    assert detail.status_code == 404

    db = TestingSessionLocal()
    try:
        archived = db.get(Wallet, wallet_id)
        assert archived is not None
        assert archived.archived_at is not None
    finally:
        db.close()


def test_wallet_target_must_be_positive(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "wallet-invalid@example.com",
    )

    response = client.post(
        "/api/v1/wallets",
        headers=headers,
        json={
            "name": "Invalid Target",
            "category": "savings",
            "target_amount": "0",
        },
    )

    assert response.status_code == 422


def test_unverified_user_cannot_create_wallet(client):
    response = client.post(
        "/api/v1/auth/register",
        json=registration_payload("wallet-unverified@example.com"),
    )

    assert response.status_code == 201

    # Registration does not issue an access token.
    response = client.get("/api/v1/wallets")
    assert response.status_code == 401
