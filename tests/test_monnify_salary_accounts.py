from types import SimpleNamespace

import httpx
import json
import pytest

from app.providers.monnify import MonnifyClient, MonnifyError
from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProvisioningRequest,
)
from app.providers.salary_accounts.monnify import MonnifySalaryAccountProvider


def test_monnify_client_rejects_non_sandbox_hosts():
    with pytest.raises(ValueError, match="Sandbox"):
        MonnifyClient(api_key="key", secret_key="secret", base_url="https://api.monnify.com")


def test_monnify_client_authenticates_and_calls_reserved_account_endpoint():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path == "/api/v1/auth/login":
            assert request.headers.get("Authorization", "").startswith("Basic ")
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": {"accessToken": "sandbox-token", "expiresIn": 3600},
            })
        assert request.headers["Authorization"] == "Bearer sandbox-token"
        return httpx.Response(200, json={
            "requestSuccessful": True,
            "responseBody": {"accountReference": "ps_dva_1_test", "currencyCode": "NGN", "accounts": []},
        })

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = MonnifyClient(
        api_key="sandbox-key", secret_key="sandbox-secret",
        base_url="https://sandbox.monnify.com", http_client=http,
    )
    try:
        body = client.get_reserved_account("ps_dva_1_test")
        assert body["accountReference"] == "ps_dva_1_test"
        assert len(calls) == 2
    finally:
        client.close()
        http.close()


def test_monnify_provider_creates_then_reads_back_reserved_account(monkeypatch):
    monkeypatch.setattr(
        "app.providers.salary_accounts.monnify.settings.monnify_contract_code",
        "contract-test",
    )

    class FakeClient:
        def __init__(self):
            self.create_args = None
            self.closed = False

        def reserve_account(self, **kwargs):
            self.create_args = kwargs
            return {"accountReference": kwargs["account_reference"]}

        def get_reserved_account(self, reference):
            return {
                "accountReference": reference,
                "currencyCode": "NGN",
                "status": "ACTIVE",
                "accounts": [{
                    "accountNumber": "1234567890",
                    "bankName": "Monnify Sandbox Bank",
                    "accountName": "Prince Test",
                }],
            }

        def close(self):
            self.closed = True

    fake = FakeClient()
    provider = MonnifySalaryAccountProvider(client=fake)
    result = provider.request_salary_account(SalaryAccountProvisioningRequest(
        user_reference="123",
        idempotency_key="idempotency-key-long-enough",
        currency_code="NGN",
        email="customer@example.test",
        first_name="Prince",
        last_name="Test",
        identity_type="BVN",
        identity_number="12345678901",
        consent_to_dva_identity_validation=True,
    ))

    assert result.provider_name == "monnify"
    assert result.status == ProviderProvisioningStatus.SUCCEEDED
    assert result.account_number == "1234567890"
    assert fake.create_args["identity_type"] == "BVN"


@pytest.mark.parametrize("identity_type,identity_number", [
    ("BVN", "1234567890"),
    ("NIN", "1234567890"),
    ("OTHER", "12345678901"),
])
def test_monnify_provider_rejects_invalid_identity(identity_type, identity_number, monkeypatch):
    class UnusedClient:
        def reserve_account(self, **kwargs):
            raise AssertionError("Must reject invalid identity before API call")

    provider = MonnifySalaryAccountProvider(client=UnusedClient())
    request = SalaryAccountProvisioningRequest(
        user_reference="123",
        idempotency_key="idempotency-key-long-enough",
        email="customer@example.test",
        first_name="Test",
        identity_type=identity_type,
        identity_number=identity_number,
        consent_to_dva_identity_validation=True,
    )
    with pytest.raises(ValueError):
        provider.request_salary_account(request)


def test_monnify_readback_failure_after_create_remains_uncertain(monkeypatch):
    monkeypatch.setattr(
        "app.providers.salary_accounts.monnify.settings.monnify_contract_code",
        "contract-test",
    )

    class CreatedButUnreadableClient:
        def __init__(self):
            self.create_called = False

        def reserve_account(self, **kwargs):
            self.create_called = True

        def get_reserved_account(self, reference):
            raise MonnifyError("Temporary read failure", code="http_503", retryable=True)

    fake = CreatedButUnreadableClient()
    provider = MonnifySalaryAccountProvider(client=fake)
    request = SalaryAccountProvisioningRequest(
        user_reference="123",
        idempotency_key="monnify-readback-uncertain",
        currency_code="NGN",
        email="customer@example.test",
        first_name="Prince",
        last_name="Test",
        identity_type="NIN",
        identity_number="12345678901",
        consent_to_dva_identity_validation=True,
    )
    with pytest.raises(RuntimeError, match="read-back failed") as error:
        provider.request_salary_account(request)
    assert error.value.provider_request_reference.startswith("ps_dva_123_")
    assert fake.create_called is True


def test_monnify_client_lists_banks_and_validates_bank_account():
    def handler(request):
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": {"accessToken": "sandbox-token", "expiresIn": 3600},
            })
        assert request.headers["Authorization"] == "Bearer sandbox-token"
        if request.url.path == "/api/v1/banks":
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": [{"code": "058", "name": "GTBank"}],
            })
        assert request.url.path == "/api/v2/disbursements/account/validate"
        assert request.url.params["accountNumber"] == "0123456789"
        assert request.url.params["bankCode"] == "058"
        return httpx.Response(200, json={
            "requestSuccessful": True,
            "responseBody": {
                "accountNumber": "0123456789",
                "accountName": "Ada Example",
                "bankCode": "058",
                "bankName": "GTBank",
            },
        })

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = MonnifyClient(
        api_key="sandbox-key",
        secret_key="sandbox-secret",
        base_url="https://sandbox.monnify.com",
        http_client=http,
    )
    try:
        banks = client.list_banks()
        account = client.validate_bank_account(
            account_number="0123456789",
            bank_code="058",
        )
        assert banks == [{"code": "058", "name": "GTBank"}]
        assert account["accountName"] == "Ada Example"
    finally:
        client.close()
        http.close()



def test_monnify_client_verifies_collection_by_transaction_reference():
    def handler(request):
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": {"accessToken": "sandbox-token", "expiresIn": 3600},
            })
        assert request.url.path == "/api/v2/merchant/transactions/query"
        assert request.url.params["transactionReference"] == "MNFY|TEST|0001"
        return httpx.Response(200, json={
            "requestSuccessful": True,
            "responseBody": {
                "transactionReference": "MNFY|TEST|0001",
                "paymentReference": "PAY|TEST|0001",
                "paymentStatus": "PAID",
                "amountPaid": "100.00",
                "settlementAmount": "100.00",
                "currencyCode": "NGN",
                "paidOn": "2026-12-12T10:30:00.000+0000",
            },
        })

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = MonnifyClient(
        api_key="sandbox-key",
        secret_key="sandbox-secret",
        base_url="https://sandbox.monnify.com",
        http_client=http,
    )
    try:
        result = client.verify_transaction(transaction_reference="MNFY|TEST|0001")
        assert result["paymentStatus"] == "PAID"
        assert result["settlementAmount"] == "100.00"
    finally:
        client.close()
        http.close()



def test_monnify_disbursement_client_builds_required_single_transfer_payload():
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": {"accessToken": "sandbox-token", "expiresIn": 3600},
            })
        if request.url.path == "/api/v2/disbursements/single":
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": {"reference": "paysplit-ref-1001", "status": "PENDING_AUTHORIZATION"},
            })
        if request.url.path == "/api/v2/disbursements/single/validate-otp":
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": {"reference": "paysplit-ref-1001", "status": "SUCCESS"},
            })
        if request.url.path == "/api/v2/disbursements/single/summary":
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": {"reference": "paysplit-ref-1001", "status": "SUCCESS"},
            })
        if request.url.path == "/api/v2/disbursements/wallet-balance":
            return httpx.Response(200, json={
                "requestSuccessful": True,
                "responseBody": {"accountNumber": "1234567890", "availableBalance": "1000.00"},
            })
        raise AssertionError(request.url.path)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = MonnifyClient(
        api_key="sandbox-key",
        secret_key="sandbox-secret",
        base_url="https://sandbox.monnify.com",
        http_client=http,
    )
    try:
        created = client.initiate_single_transfer(
            amount="100.00",
            reference="paysplit-ref-1001",
            narration="PaySplit beneficiary transfer",
            destination_bank_code="058",
            destination_account_number="0123456789",
            destination_account_name="Ada Example",
            currency="NGN",
            source_account_number="1234567890",
        )
        assert created["status"] == "PENDING_AUTHORIZATION"
        authorized = client.validate_single_transfer_otp(
            reference="paysplit-ref-1001",
            authorization_code="123456",
        )
        assert authorized["status"] == "SUCCESS"
        summary = client.get_single_transfer_summary(reference="paysplit-ref-1001")
        balance = client.get_disbursement_wallet_balance(account_number="1234567890")
        assert summary["reference"] == "paysplit-ref-1001"
        assert balance["availableBalance"] == "1000.00"
        transfer_request = next(
            item for item in requests if item.url.path == "/api/v2/disbursements/single"
        )
        body = json.loads(transfer_request.content)
        assert body["destinationAccountName"] == "Ada Example"
        assert body["sourceAccountNumber"] == "1234567890"
    finally:
        client.close()
        http.close()


def test_monnify_reserved_account_parser_accepts_documented_active_response():
    body = {
        "accountReference": "ps_dva_test_123",
        "currencyCode": "NGN",
        "status": "ACTIVE",
        "accountName": "PaySplit Customer",
        "accounts": [
            {
                "accountNumber": "1234567890",
                "bankName": "Wema Bank",
                "accountName": "PaySplit Customer",
            },
            {
                "accountNumber": "0987654321",
                "bankName": "Sterling Bank",
                "accountName": "PaySplit Customer",
            },
        ],
    }

    details = MonnifySalaryAccountProvider._extract_details(
        body, "ps_dva_test_123", "NGN"
    )

    assert details == ("1234567890", "Wema Bank", "PaySplit Customer")


def test_monnify_reserved_account_parser_uses_parent_account_name_when_needed():
    body = {
        "accountReference": "ps_dva_test_456",
        "currencyCode": "NGN",
        "status": "ACTIVE",
        "accountName": "PaySplit Customer",
        "accounts": [
            {
                "accountNumber": "1234567890",
                "bankName": "Wema Bank",
            },
        ],
    }

    details = MonnifySalaryAccountProvider._extract_details(
        body, "ps_dva_test_456", "NGN"
    )

    assert details == ("1234567890", "Wema Bank", "PaySplit Customer")


def test_monnify_reserved_account_parser_accepts_single_top_level_account():
    body = {
        "accountReference": "ps_dva_test_789",
        "currencyCode": "NGN",
        "status": "ACTIVE",
        "accountNumber": "1234567890",
        "bankName": "Wema Bank",
        "accountName": "PaySplit Customer",
    }

    details = MonnifySalaryAccountProvider._extract_details(
        body, "ps_dva_test_789", "NGN"
    )

    assert details == ("1234567890", "Wema Bank", "PaySplit Customer")


@pytest.mark.parametrize("status", ["PENDING", "INACTIVE", ""])
def test_monnify_reserved_account_parser_does_not_activate_non_active_accounts(status):
    body = {
        "accountReference": "ps_dva_test_pending",
        "currencyCode": "NGN",
        "status": status,
        "accounts": [
            {
                "accountNumber": "1234567890",
                "bankName": "Wema Bank",
                "accountName": "PaySplit Customer",
            },
        ],
    }

    assert MonnifySalaryAccountProvider._extract_details(
        body, "ps_dva_test_pending", "NGN"
    ) is None


@pytest.mark.parametrize(
    "body,expected_reason",
    [
        ({}, "reference_mismatch"),
        (
            {"accountReference": "expected", "currencyCode": "USD", "status": "ACTIVE"},
            "currency_mismatch",
        ),
        (
            {"accountReference": "expected", "currencyCode": "NGN", "accounts": []},
            "status_missing",
        ),
        (
            {"accountReference": "expected", "currencyCode": "NGN", "status": "PENDING"},
            "status_not_active",
        ),
        (
            {"accountReference": "expected", "currencyCode": "NGN", "status": "ACTIVE", "accounts": []},
            "accounts_missing",
        ),
        (
            {
                "accountReference": "expected",
                "currencyCode": "NGN",
                "status": "ACTIVE",
                "accounts": [{"accountNumber": "bad", "bankName": "Bank"}],
            },
            "no_valid_account_entry",
        ),
    ],
)
def test_monnify_reserved_account_inspection_returns_safe_reason(body, expected_reason):
    _, diagnostic = MonnifySalaryAccountProvider._inspect_details(
        body, "expected", "NGN"
    )
    assert diagnostic["reason"] == expected_reason
    assert set(diagnostic) == {
        "reason",
        "reference_matches",
        "currency_matches",
        "account_status",
        "account_count",
        "valid_account_details",
    }


def test_monnify_reconciliation_logs_diagnostics_without_customer_data(caplog):
    class FakeClient:
        def get_reserved_account(self, reference):
            return {
                "accountReference": reference,
                "currencyCode": "NGN",
                "status": "ACTIVE",
                "customerEmail": "private@example.test",
                "customerName": "Private Customer",
                "accounts": [{
                    "accountNumber": "1234567890",
                    "bankName": "Private Bank",
                    "accountName": "Private Customer",
                }],
            }

    provider = MonnifySalaryAccountProvider(client=FakeClient())
    result = provider.reconcile_reserved_account("private-reference", "NGN")

    assert result.status == ProviderProvisioningStatus.SUCCEEDED
    assert "reason=valid" in caplog.text
    assert "account_count=1" in caplog.text
    for sensitive_value in (
        "1234567890",
        "private@example.test",
        "Private Customer",
        "Private Bank",
        "private-reference",
    ):
        assert sensitive_value not in caplog.text
