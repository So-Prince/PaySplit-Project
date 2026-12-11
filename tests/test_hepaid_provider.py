import httpx
import pytest
from pydantic import ValidationError

from app.schemas.salary_account import HePaidVirtualAccountIdentityRequest
from app.core.config import Settings
from pydantic import SecretStr

from app.providers.hepaid import HePaidClient, HePaidError


def _client(handler):
    return HePaidClient(
        secret_key="hp_test_sk_unit_test_only",
        transport=httpx.MockTransport(handler),
    )


def test_list_banks_uses_documented_query_and_maps_logo():
    def handler(request):
        assert request.url.path == "/v1/banks"
        assert request.url.params["currency"] == "NGN"
        return httpx.Response(200, json={"success": True, "data": [
            {"code": "044", "name": "Access Bank", "logoUrl": "https://cdn.test/access.png"},
            {"code": "090449", "name": "REX MFB", "logoUrl": None},
        ], "error": None})
    client = _client(handler)
    try:
        banks = client.list_banks()
        assert [(b.code, b.name, b.logo_url) for b in banks] == [
            ("044", "Access Bank", "https://cdn.test/access.png"),
            ("090449", "REX MFB", None),
        ]
    finally:
        client.close()


def test_resolve_bank_account_uses_camel_case_query_and_exact_name():
    def handler(request):
        assert request.url.path == "/v1/banks/resolve"
        assert request.url.params["bankCode"] == "058"
        assert request.url.params["accountNumber"] == "0123456789"
        return httpx.Response(200, json={"success": True, "data": {
            "bankCode": "058", "accountNumber": "0123456789",
            "accountName": "CHUKWU EMEKA JOHN", "bankName": "GTBank",
        }, "error": None})
    client = _client(handler)
    try:
        resolved = client.resolve_bank_account(account_number="0123456789", bank_code="058")
        assert resolved.account_name == "CHUKWU EMEKA JOHN"
    finally:
        client.close()


def test_write_requires_idempotency_key_and_sends_it():
    def handler(request):
        assert request.headers["Idempotency-Key"] == "virtual-account:user:1"
        return httpx.Response(200, json={
            "success": True, "data": {"reference": "pay_1", "status": "Active",
            "currency": "NGN", "accounts": []}, "error": None,
        })
    client = _client(handler)
    try:
        with pytest.raises(ValueError):
            client.create_virtual_account(
                reference="pay_1", customer_email="person@example.com",
                customer_name="Person", external_id="u-1", idempotency_key="",
                identity={"number": "12345678901"},
            )
        # Valid key reaches the provider and is included in the request.
        result = client.create_virtual_account(
            reference="pay_1", customer_email="person@example.com",
            customer_name="Person", external_id="u-1", idempotency_key="virtual-account:user:1",
            identity={"number": "12345678901"},
        )
        assert result.reference == "pay_1"
    finally:
        client.close()


def test_transfer_response_accepts_all_documented_final_states():
    for status in ("Pending", "Processing", "Succeeded", "Failed", "Reversed"):
        transfer = HePaidClient._transfer_from_data({
            "reference": "payout_1", "status": status, "amount": 50000,
            "currency": "NGN", "fee": 100, "id": "transfer-id",
        }, expected_reference="payout_1")
        assert transfer.status == status


def test_write_5xx_is_reported_as_retryable_but_not_silent():
    client = _client(lambda request: httpx.Response(503, json={
        "success": False, "data": None,
        "error": {"code": "gateway_unavailable", "message": "unavailable"},
    }))
    try:
        with pytest.raises(HePaidError) as error:
            client.create_transfer(
                reference="payout_1", amount_minor=50000, currency="NGN",
                bank_code="058", account_number="0123456789",
                account_name="PERSON NAME", narration="Salary split",
                idempotency_key="payout:1:attempt:1",
            )
        assert error.value.code == "gateway_unavailable"
        assert error.value.retryable is True
    finally:
        client.close()



def test_hepaid_transfer_response_rejects_invalid_amount_fee_and_currency():
    base = {
        "reference": "payout_1",
        "status": "Pending",
        "amount": 50000,
        "currency": "NGN",
        "fee": 100,
    }
    invalid_payloads = [
        {**base, "amount": -1},
        {**base, "amount": 50},
        {**base, "fee": -1},
        {**base, "currency": ""},
        {**base, "currency": "NAIRA"},
    ]
    for payload in invalid_payloads:
        with pytest.raises(HePaidError):
            HePaidClient._transfer_from_data(
                payload, expected_reference="payout_1"
            )


def test_hepaid_server_error_500_is_retryable():
    client = _client(lambda request: httpx.Response(500, json={
        "success": False,
        "data": None,
        "error": {"code": "internal_error", "message": "try again"},
    }))
    try:
        with pytest.raises(HePaidError) as error:
            client.get_transfer(reference="payout_1")
        assert error.value.code == "internal_error"
        assert error.value.retryable is True
    finally:
        client.close()


def test_hepaid_virtual_account_identity_requires_exactly_eleven_digits():
    valid = HePaidVirtualAccountIdentityRequest(
        consent_to_identity_validation=True,
        identity_type="NIN",
        identity_number="12345678901",
    )
    assert valid.identity_number == "12345678901"

    for value in ("1234567890", "1234567890A", "123456789012", "abcdefghijk"):
        with pytest.raises(ValidationError):
            HePaidVirtualAccountIdentityRequest(
                consent_to_identity_validation=True,
                identity_type="BVN",
                identity_number=value,
            )


def _settings(**overrides):
    values = {
        "database_url": "sqlite:///./test.db",
        "secret_key": SecretStr("unit-test-secret-key-with-more-than-thirty-two-characters"),
        "salary_account_provider": "disabled",
        "payout_provider": "disabled",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_hepaid_live_key_is_rejected_outside_production():
    with pytest.raises(ValueError, match="Live HePaid credentials require production"):
        _settings(
            app_env="development",
            hepaid_secret_key=SecretStr("hp_live_sk_unit_test"),
            hepaid_base_url="https://api.hepaid.com/v1",
            hepaid_live_api_available=True,
        )


def test_hepaid_live_key_requires_explicit_api_availability():
    with pytest.raises(ValueError, match="Live HePaid credentials require production"):
        _settings(
            app_env="production",
            hepaid_secret_key=SecretStr("hp_live_sk_unit_test"),
            hepaid_base_url="https://api.hepaid.com/v1",
            hepaid_live_api_available=False,
        )


def test_hepaid_live_key_requires_production_api_url():
    with pytest.raises(ValueError, match="Live HePaid credentials require production"):
        _settings(
            app_env="production",
            hepaid_secret_key=SecretStr("hp_live_sk_unit_test"),
            hepaid_base_url="https://hepaid-be-dev-14573850302.europe-west1.run.app/v1",
            hepaid_live_api_available=True,
        )


def test_hepaid_test_key_is_limited_to_test_api():
    with pytest.raises(ValueError, match="test credentials can only use"):
        _settings(
            app_env="development",
            hepaid_secret_key=SecretStr("hp_test_sk_unit_test"),
            hepaid_base_url="https://api.hepaid.com/v1",
        )


def test_hepaid_get_timeout_is_retryable():
    client = _client(lambda request: (_ for _ in ()).throw(
        httpx.ReadTimeout("read timed out")
    ))
    try:
        with pytest.raises(HePaidError) as error:
            client.get_transfer(reference="payout_1")
        assert error.value.code == "gateway_unavailable"
        assert error.value.retryable is True
    finally:
        client.close()


def test_hepaid_post_timeout_is_unknown_and_not_blindly_retryable():
    client = _client(lambda request: (_ for _ in ()).throw(
        httpx.ReadTimeout("write timed out")
    ))
    try:
        with pytest.raises(HePaidError) as error:
            client.create_transfer(
                reference="payout_1",
                amount_minor=50000,
                currency="NGN",
                bank_code="058",
                account_number="0123456789",
                account_name="PERSON NAME",
                narration="Salary split",
                idempotency_key="payout:1:attempt:1",
            )
        assert error.value.code == "provider_outcome_unknown"
        assert error.value.retryable is False
    finally:
        client.close()



def test_get_virtual_account_uses_reference_path_and_maps_active_account():
    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/v1/virtual-accounts/salary_user_42"
        assert "Idempotency-Key" not in request.headers
        return httpx.Response(200, json={
            "success": True,
            "data": {
                "id": "provider-account-id",
                "reference": "salary_user_42",
                "mode": "Test",
                "status": "Active",
                "currency": "NGN",
                "accountName": "PaySplit - Example User",
                "customer": {"email": "user@example.com"},
                "accounts": [{
                    "bankCode": "50515",
                    "bankName": "Moniepoint MFB",
                    "accountNumber": "6254727989",
                    "accountName": "PaySplit - Example User",
                }],
                "identityType": "Nin",
                "failureReason": None,
            },
            "error": None,
        })

    client = _client(handler)
    try:
        account = client.get_virtual_account(reference="salary_user_42")
        assert account.reference == "salary_user_42"
        assert account.status == "Active"
        assert account.currency_code == "NGN"
        assert account.provider_id == "provider-account-id"
        assert account.accounts[0]["accountNumber"] == "6254727989"
        assert account.accounts[0]["bankName"] == "Moniepoint MFB"
    finally:
        client.close()


@pytest.mark.parametrize("status", ["Pending", "Failed", "Deallocated"])
def test_get_virtual_account_preserves_documented_non_active_statuses(status):
    client = _client(lambda request: httpx.Response(200, json={
        "success": True,
        "data": {
            "reference": "salary_user_42",
            "status": status,
            "currency": "NGN",
            "accounts": [],
        },
        "error": None,
    }))
    try:
        account = client.get_virtual_account(reference="salary_user_42")
        assert account.status == status
        assert account.accounts == ()
    finally:
        client.close()


def test_get_virtual_account_rejects_reference_or_currency_mismatch():
    for data in (
        {"reference": "different", "status": "Active", "currency": "NGN", "accounts": []},
        {"reference": "salary_user_42", "status": "Active", "currency": "USD", "accounts": []},
    ):
        client = _client(lambda request, data=data: httpx.Response(200, json={
            "success": True, "data": data, "error": None,
        }))
        try:
            with pytest.raises(HePaidError) as error:
                client.get_virtual_account(reference="salary_user_42")
            assert error.value.code == "provider_response_mismatch"
        finally:
            client.close()



def test_hepaid_client_rejects_unapproved_test_host_before_network_call():
    with pytest.raises(ValueError, match="test credentials can only use"):
        HePaidClient(
            secret_key="hp_test_sk_unit_test_only",
            base_url="https://attacker.example/v1",
        )


def test_hepaid_client_rejects_test_key_on_production_host():
    with pytest.raises(ValueError, match="test credentials can only use"):
        HePaidClient(
            secret_key="hp_test_sk_unit_test_only",
            base_url="https://api.hepaid.com/v1",
        )


def test_hepaid_client_rejects_live_key_on_test_host():
    with pytest.raises(ValueError, match="live credentials can only use"):
        HePaidClient(
            secret_key="hp_live_sk_unit_test_only",
            base_url="https://hepaid-be-dev-14573850302.europe-west1.run.app/v1",
        )
