import httpx

from app.providers.hepaid import HePaidClient
from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus, SalaryAccountProvisioningRequest,
)
from app.providers.salary_accounts.hepaid import HePaidSalaryAccountProvider


def test_hepaid_salary_provider_creates_and_maps_active_virtual_account():
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/v1/virtual-accounts"
        assert request.headers["Idempotency-Key"] == "stable-provider-idempotency"
        payload = __import__("json").loads(request.content)
        assert payload["reference"].startswith("ps_salary_")
        assert payload["customer"]["email"] == "user@example.com"
        assert payload["identity"] == {"number": "12345678901", "type": "NIN"}
        return httpx.Response(200, json={
            "success": True,
            "data": {
                "id": "va-provider-id",
                "reference": payload["reference"],
                "status": "Active",
                "currency": "NGN",
                "accounts": [{
                    "bankCode": "058", "bankName": "GTBank",
                    "accountNumber": "0123456789",
                    "accountName": "PAYSplit USER",
                }],
            },
            "error": None,
        })

    client = HePaidClient(
        secret_key="hp_test_sk_unit_test_only",
        transport=httpx.MockTransport(handler),
    )
    provider = HePaidSalaryAccountProvider(client=client)
    try:
        result = provider.request_salary_account(SalaryAccountProvisioningRequest(
            user_reference="42",
            idempotency_key="stable-provider-idempotency",
            currency_code="NGN",
            email="user@example.com",
            first_name="PaySplit",
            last_name="User",
            identity_type="NIN",
            identity_number="12345678901",
        ))
    finally:
        provider.close()

    assert result.provider_name == "hepaid"
    assert result.status == ProviderProvisioningStatus.SUCCEEDED
    assert result.provider_account_reference == result.provider_request_reference
    assert result.account_number == "0123456789"
    assert result.bank_name == "GTBank"


def test_hepaid_salary_provider_maps_definitive_4xx_to_failed_result():
    def handler(request):
        return httpx.Response(422, json={
            "success": False,
            "data": None,
            "error": {
                "code": "identity_required",
                "message": "An identity is required.",
                "details": None,
            },
        })

    client = HePaidClient(
        secret_key="hp_test_sk_unit_test_only",
        transport=httpx.MockTransport(handler),
    )
    provider = HePaidSalaryAccountProvider(client=client)
    try:
        result = provider.request_salary_account(SalaryAccountProvisioningRequest(
            user_reference="42",
            idempotency_key="new-identity-request-key",
            currency_code="NGN",
            email="user@example.com",
            first_name="Test",
            identity_type="NIN",
            identity_number="12345678901",
        ))
    finally:
        provider.close()

    assert result.status == ProviderProvisioningStatus.FAILED
    assert result.failure_code == "hepaid_identity_required"
    assert result.failure_message == (
        "HePaid rejected the virtual-account provisioning request."
    )
