from types import SimpleNamespace

from tests.test_beneficiaries import create_verified_user, beneficiary_payload


class MonnifyBeneficiaryProvider:
    name = "monnify"

    def __init__(self):
        self.closed = False

    def resolve_account(self, *, account_number, bank_code):
        return SimpleNamespace(
            account_name="Example Recipient",
            account_number=account_number,
            bank_code=bank_code,
        )

    def close(self):
        self.closed = True


def test_verified_beneficiary_marks_recipient_not_required_for_monnify(
    client, caplog, monkeypatch
):
    headers = create_verified_user(client, caplog, "monnify-recipient@example.com")
    provider = MonnifyBeneficiaryProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post("/api/v1/beneficiaries", headers=headers, json=payload)
    assert created.status_code == 201
    beneficiary_id = created.json()["id"]
    assert provider.closed is True

    response = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert response.status_code == 200
    from sqlalchemy import select
    from app.models.destinations import Beneficiary
    from tests.conftest import TestingSessionLocal

    db = TestingSessionLocal()
    try:
        saved = db.scalar(select(Beneficiary).where(Beneficiary.id == beneficiary_id))
        assert saved.provider_recipient_status == "not_required"
        assert saved.provider_recipient_code is None
    finally:
        db.close()


def test_unverified_beneficiary_cannot_be_provisioned(client, caplog):
    headers = create_verified_user(client, caplog, "monnify-unverified@example.com")
    created = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )
    assert created.status_code == 201
    response = client.post(
        f"/api/v1/beneficiaries/{created.json()['id']}/provision-recipient",
        headers=headers,
    )
    assert response.status_code == 409


def test_user_cannot_provision_another_users_beneficiary(client, caplog, monkeypatch):
    owner_headers = create_verified_user(client, caplog, "monnify-owner@example.com")
    other_headers = create_verified_user(client, caplog, "monnify-other@example.com")
    provider = MonnifyBeneficiaryProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post("/api/v1/beneficiaries", headers=owner_headers, json=payload)
    response = client.post(
        f"/api/v1/beneficiaries/{created.json()['id']}/provision-recipient",
        headers=other_headers,
    )
    assert response.status_code == 404


def test_account_detail_change_invalidates_old_recipient_state(client, caplog, monkeypatch):
    headers = create_verified_user(client, caplog, "monnify-details-change@example.com")
    provider = MonnifyBeneficiaryProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post("/api/v1/beneficiaries", headers=headers, json=payload)
    beneficiary_id = created.json()["id"]
    changed = client.patch(
        f"/api/v1/beneficiaries/{beneficiary_id}",
        headers=headers,
        json={"account_number": "9876543210"},
    )
    assert changed.status_code == 200

    from sqlalchemy import select
    from app.models.destinations import Beneficiary
    from tests.conftest import TestingSessionLocal

    db = TestingSessionLocal()
    try:
        beneficiary = db.scalar(
            select(Beneficiary).where(Beneficiary.id == beneficiary_id)
        )
        assert beneficiary.provider_recipient_code is None
        assert beneficiary.provider_recipient_status == "invalidated"
    finally:
        db.close()
