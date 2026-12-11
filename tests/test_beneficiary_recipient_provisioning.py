from types import SimpleNamespace

from tests.test_beneficiaries import create_verified_user, beneficiary_payload


class RecipientProvisioningProvider:
    name = "paystack"

    def __init__(self, create_error=None):
        self.create_calls = 0
        self.closed = False
        self.create_error = create_error

    def resolve_account(self, *, account_number, bank_code):
        return SimpleNamespace(
            account_name="Example Recipient",
            account_number=account_number,
            bank_code=bank_code,
        )

    def create_recipient(
        self, *, name, account_number, bank_code, currency_code
    ):
        self.create_calls += 1
        if self.create_error is not None:
            raise self.create_error
        assert name == "Example Recipient"
        assert account_number == "0123456789"
        assert bank_code == "058"
        assert currency_code == "NGN"
        return SimpleNamespace(
            recipient_code="RCP_test_123",
            name=name,
            account_number_last4=account_number[-4:],
            bank_code=bank_code,
        )

    def close(self):
        self.closed = True


def test_verified_beneficiary_can_be_provisioned_idempotently(
    client, caplog, monkeypatch
):
    headers = create_verified_user(
        client, caplog, "recipient-provisioning@example.com"
    )
    provider = RecipientProvisioningProvider()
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
    beneficiary_id = created.json()["id"]

    first = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json()["account_validation_status"] == "verified"
    assert provider.create_calls == 1

    second = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert second.status_code == 200
    assert provider.create_calls == 1
    assert provider.closed is True


def test_unverified_beneficiary_cannot_be_provisioned(
    client, caplog, monkeypatch
):
    headers = create_verified_user(
        client, caplog, "recipient-unverified@example.com"
    )
    provider = RecipientProvisioningProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )

    created = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json=beneficiary_payload(),
    )
    assert created.status_code == 201
    beneficiary_id = created.json()["id"]

    response = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert response.status_code == 409
    assert provider.create_calls == 0


def test_user_cannot_provision_another_users_beneficiary(
    client, caplog, monkeypatch
):
    owner_headers = create_verified_user(
        client, caplog, "recipient-owner@example.com"
    )
    other_headers = create_verified_user(
        client, caplog, "recipient-other@example.com"
    )
    provider = RecipientProvisioningProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )

    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post(
        "/api/v1/beneficiaries", headers=owner_headers, json=payload
    )
    beneficiary_id = created.json()["id"]

    response = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=other_headers,
    )
    assert response.status_code == 404
    assert provider.create_calls == 0



def test_ambiguous_recipient_creation_blocks_blind_retry(
    client, caplog, monkeypatch
):
    from app.services.payout_providers import PayoutProviderError

    headers = create_verified_user(
        client, caplog, "recipient-unknown-outcome@example.com"
    )
    provider = RecipientProvisioningProvider(
        create_error=PayoutProviderError(
            "Paystack outcome unknown.",
            code="provider_outcome_unknown",
            retryable=False,
        )
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post(
        "/api/v1/beneficiaries", headers=headers, json=payload
    )
    beneficiary_id = created.json()["id"]

    first = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert first.status_code == 502

    second = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert second.status_code == 409
    assert "reconcile" in second.json()["detail"].lower()
    assert provider.create_calls == 1


def test_account_detail_change_invalidates_provisioned_recipient(
    client, caplog, monkeypatch
):
    headers = create_verified_user(
        client, caplog, "recipient-details-change@example.com"
    )
    provider = RecipientProvisioningProvider()
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post(
        "/api/v1/beneficiaries", headers=headers, json=payload
    )
    beneficiary_id = created.json()["id"]

    provisioned = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert provisioned.status_code == 200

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


def test_definitive_recipient_rejection_can_be_retried(
    client, caplog, monkeypatch
):
    from app.services.payout_providers import PayoutProviderError

    headers = create_verified_user(
        client, caplog, "recipient-definitive-retry@example.com"
    )
    provider = RecipientProvisioningProvider(
        create_error=PayoutProviderError(
            "Recipient rejected.",
            code="provider_rejected",
            retryable=False,
        )
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.beneficiaries.get_payout_provider",
        lambda: provider,
    )
    payload = beneficiary_payload()
    payload["bank_code"] = "058"
    created = client.post(
        "/api/v1/beneficiaries", headers=headers, json=payload
    )
    beneficiary_id = created.json()["id"]

    first = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert first.status_code == 502
    provider.create_error = None

    second = client.post(
        f"/api/v1/beneficiaries/{beneficiary_id}/provision-recipient",
        headers=headers,
    )
    assert second.status_code == 200
    assert provider.create_calls == 2
