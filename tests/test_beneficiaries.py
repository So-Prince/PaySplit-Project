import re

from sqlalchemy import select

from tests.test_auth import registration_payload
from tests.conftest import TestingSessionLocal
from app.models.destinations import Beneficiary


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


def beneficiary_payload():
    return {
        "name": "Family Recipient",
        "category": "family",
        "bank_name": "Example Bank",
        "account_number": "0123456789",
        "account_name": "Example Recipient",
        "narration": "Monthly support",
    }


def test_beneficiary_endpoints_require_authentication(client):
    response = client.get("/api/v1/beneficiaries")
    assert response.status_code == 401


def test_user_can_create_beneficiary_with_masked_account_number(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "beneficiary-create@example.com",
    )

    response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )

    assert response.status_code == 201

    data = response.json()

    assert data["name"] == "Family Recipient"
    assert data["category"] == "family"
    assert data["bank_name"] == "Example Bank"
    assert data["account_number_masked"] == "******6789"
    assert data["account_validation_status"] == "not_integrated"
    assert data["account_name_source"] == "user_provided"
    assert data["split_rule_status"] == "not_integrated"
    assert data["transfer_history_status"] == "not_integrated"

    # The API must never return the plaintext or encrypted account number.
    assert "account_number" not in data
    assert "account_number_encrypted" not in data
    assert "0123456789" not in response.text


def test_beneficiary_account_number_is_encrypted_in_database(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "beneficiary-encryption@example.com",
    )

    client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )

    db = TestingSessionLocal()
    try:
        beneficiary = db.scalar(
            select(Beneficiary).where(
                Beneficiary.name == "Family Recipient"
            )
        )

        assert beneficiary is not None
        assert beneficiary.account_number_encrypted != "0123456789"
        assert "0123456789" not in beneficiary.account_number_encrypted
        assert beneficiary.account_number_last4 == "6789"
    finally:
        db.close()


def test_user_can_list_and_retrieve_beneficiaries(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "beneficiary-list@example.com",
    )

    created = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )

    beneficiary_id = created.json()["id"]

    listing = client.get(
        "/api/v1/beneficiaries",
        headers=headers,
    )

    assert listing.status_code == 200
    assert len(listing.json()) == 1

    detail = client.get(
        f"/api/v1/beneficiaries/{beneficiary_id}",
        headers=headers,
    )

    assert detail.status_code == 200
    assert detail.json()["id"] == beneficiary_id
    assert detail.json()["account_number_masked"] == "******6789"


def test_user_cannot_access_another_users_beneficiary(client, caplog):
    owner_headers = create_verified_user(
        client,
        caplog,
        "beneficiary-owner@example.com",
    )

    other_headers = create_verified_user(
        client,
        caplog,
        "beneficiary-other@example.com",
    )

    created = client.post(
        "/api/v1/beneficiaries",
        headers=owner_headers,
        json=beneficiary_payload(),
    )

    beneficiary_id = created.json()["id"]

    response = client.get(
        f"/api/v1/beneficiaries/{beneficiary_id}",
        headers=other_headers,
    )

    assert response.status_code == 404


def test_user_can_update_beneficiary(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "beneficiary-update@example.com",
    )

    created = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )

    beneficiary_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/beneficiaries/{beneficiary_id}",
        headers=headers,
        json={
            "name": "Updated Recipient",
            "account_number": "9876543210",
        },
    )

    assert response.status_code == 200

    data = response.json()
    assert data["name"] == "Updated Recipient"
    assert data["account_number_masked"] == "******3210"
    assert data["account_name"] is None
    assert data["account_name_source"] is None
    assert data["account_validation_status"] == "not_integrated"


def test_beneficiary_account_number_must_be_ten_digits(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "beneficiary-invalid-account@example.com",
    )

    payload = beneficiary_payload()
    payload["account_number"] = "12345"

    response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 422


def test_user_can_archive_beneficiary(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "beneficiary-archive@example.com",
    )

    created = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )

    beneficiary_id = created.json()["id"]

    response = client.delete(
        f"/api/v1/beneficiaries/{beneficiary_id}",
        headers=headers,
    )

    assert response.status_code == 200

    detail = client.get(
        f"/api/v1/beneficiaries/{beneficiary_id}",
        headers=headers,
    )

    assert detail.status_code == 404

    db = TestingSessionLocal()
    try:
        archived = db.get(Beneficiary, beneficiary_id)
        assert archived is not None
        assert archived.archived_at is not None
    finally:
        db.close()


def test_beneficiary_creation_does_not_create_a_transfer(
    client,
    caplog,
):
    headers = create_verified_user(
        client,
        caplog,
        "beneficiary-no-transfer@example.com",
    )

    response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )

    assert response.status_code == 201
    assert response.json()["account_validation_status"] == "not_integrated"
    assert response.json()["transfer_history_status"] == "not_integrated"


def test_account_number_cannot_be_set_to_null(client, caplog):
    headers = create_verified_user(
        client,
        caplog,
        "beneficiary-null-account@example.com",
    )

    created = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )

    beneficiary_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/beneficiaries/{beneficiary_id}",
        headers=headers,
        json={"account_number": None},
    )

    assert response.status_code == 422


class FakePayoutProvider:
    name = "paystack"

    def __init__(self, account_name="Example Recipient"):
        self.account_name = account_name
        self.closed = False

    def list_banks(self):
        return [{"code": "058", "name": "Example Bank"}]

    def resolve_account(self, *, account_number, bank_code):
        from types import SimpleNamespace
        assert account_number == "0123456789"
        assert bank_code == "058"
        return SimpleNamespace(
            account_name=self.account_name,
            account_number=account_number,
            bank_code=bank_code,
        )

    def close(self):
        self.closed = True


def test_beneficiary_bank_lookup_returns_masked_account_name(
    client, caplog, monkeypatch
):
    headers = create_verified_user(
        client, caplog, "beneficiary-lookup@example.com"
    )
    provider = FakePayoutProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )

    response = client.post(
        "/api/v1/beneficiaries/resolve-account",
        headers=headers,
        json={"account_number": "0123456789", "bank_code": "058"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "account_name": "Example Recipient",
        "account_number_masked": "******6789",
        "bank_code": "058",
    }
    assert provider.closed is True


def test_beneficiary_creation_requires_confirmed_verified_account_name(
    client, caplog, monkeypatch
):
    headers = create_verified_user(
        client, caplog, "beneficiary-verified-create@example.com"
    )
    provider = FakePayoutProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"

    response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 201
    data = response.json()
    assert data["account_validation_status"] == "verified"
    assert data["account_name_source"] == "paystack"
    assert data["bank_code"] == "058"
    assert data["account_verified_at"] is not None
    assert data["account_number_masked"] == "******6789"


def test_beneficiary_creation_rejects_account_name_mismatch(
    client, caplog, monkeypatch
):
    headers = create_verified_user(
        client, caplog, "beneficiary-name-mismatch@example.com"
    )
    provider = FakePayoutProvider(account_name="Different Account Holder")
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"

    response = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=payload,
    )

    assert response.status_code == 422
    assert "does not match" in response.json()["detail"]


def test_changing_verified_bank_details_invalidates_verification(
    client, caplog, monkeypatch
):
    headers = create_verified_user(
        client, caplog, "beneficiary-verification-reset@example.com"
    )
    provider = FakePayoutProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post(
        "/api/v1/beneficiaries", headers=headers, json=payload
    )
    assert created.status_code == 201

    response = client.patch(
        f"/api/v1/beneficiaries/{created.json()['id']}",
        headers=headers,
        json={"account_number": "9876543210"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["account_validation_status"] == "not_integrated"
    assert data["account_name"] is None
    assert data["account_verified_at"] is None
    assert data["bank_code"] == "058"


def test_changing_verified_account_name_invalidates_verification(
    client, caplog, monkeypatch
):
    headers = create_verified_user(
        client, caplog, "beneficiary-account-name-reset@example.com"
    )
    provider = FakePayoutProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post(
        "/api/v1/beneficiaries", headers=headers, json=payload
    )
    assert created.status_code == 201

    response = client.patch(
        f"/api/v1/beneficiaries/{created.json()['id']}",
        headers=headers,
        json={"account_name": "A different name"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["account_validation_status"] == "not_integrated"
    assert data["account_verified_at"] is None
    assert data["account_name_source"] == "user_provided"
