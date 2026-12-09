import httpx
import pytest

from app.services.payout_providers import (
    PaystackProvider,
    PayoutProviderError,
)


def test_paystack_resolves_account_using_bank_code_and_account_number():
    def handler(request):
        assert request.url.path == "/bank/resolve"
        assert request.url.params["account_number"] == "0123456789"
        assert request.url.params["bank_code"] == "058"
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": {
                    "account_name": "Ada Example",
                    "account_number": "0123456789",
                },
            },
        )

    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(handler),
    )
    result = provider.resolve_account(
        account_number="0123456789",
        bank_code="058",
    )
    provider.close()

    assert result.account_name == "Ada Example"
    assert result.account_number == "0123456789"
    assert result.bank_code == "058"


def test_paystack_transfer_uses_minor_units_and_stable_reference():
    def handler(request):
        assert request.url.path == "/transfer"
        payload = __import__("json").loads(request.content)
        assert payload["amount"] == 125000
        assert payload["recipient"] == "RCP_test"
        assert payload["reference"] == "paysplit_test_reference_001"
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": {
                    "reference": payload["reference"],
                    "transfer_code": "TRF_test",
                    "status": "pending",
                },
            },
        )

    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(handler),
    )
    result = provider.initiate_transfer(
        amount_minor=125000,
        recipient_code="RCP_test",
        reference="paysplit_test_reference_001",
        reason="PaySplit beneficiary payout",
        currency_code="NGN",
    )
    provider.close()

    assert result.status == "pending"
    assert result.amount_minor == 125000
    assert result.provider_code == "TRF_test"


def test_paystack_timeout_is_reported_as_unknown_not_retryable():
    def handler(request):
        raise httpx.ReadTimeout("provider timed out")

    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PayoutProviderError) as exc:
        provider.initiate_transfer(
            amount_minor=10000,
            recipient_code="RCP_test",
            reference="paysplit_test_reference_002",
            reason="PaySplit beneficiary payout",
            currency_code="NGN",
        )
    provider.close()

    assert exc.value.code == "provider_outcome_unknown"
    assert exc.value.retryable is False


def test_paystack_rejects_non_ngn_and_zero_amount():
    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"status": True, "data": {}})),
    )
    with pytest.raises(PayoutProviderError):
        provider.initiate_transfer(
            amount_minor=10000,
            recipient_code="RCP_test",
            reference="paysplit_test_reference_003",
            reason="PaySplit beneficiary payout",
            currency_code="USD",
        )
    with pytest.raises(PayoutProviderError):
        provider.initiate_transfer(
            amount_minor=0,
            recipient_code="RCP_test",
            reference="paysplit_test_reference_004",
            reason="PaySplit beneficiary payout",
            currency_code="NGN",
        )
    provider.close()


def test_paystack_transfer_rejects_invalid_reference_before_network_call():
    def handler(request):
        raise AssertionError("Invalid reference must be rejected before HTTP.")

    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PayoutProviderError) as exc:
        provider.initiate_transfer(
            amount_minor=10000,
            recipient_code="RCP_test",
            reference="Invalid Reference",
            reason="PaySplit beneficiary payout",
            currency_code="NGN",
        )
    provider.close()
    assert exc.value.code == "invalid_reference"


def test_paystack_reads_ngn_balance_in_minor_units():
    def handler(request):
        assert request.url.path == "/balance"
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": [
                    {"currency": "USD", "balance": 900000},
                    {"currency": "NGN", "balance": 450000},
                ],
            },
        )

    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(handler),
    )
    balance = provider.get_balance_minor(currency_code="NGN")
    provider.close()
    assert balance == 450000


def test_paystack_transfer_server_error_is_unknown_and_not_retryable():
    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                500,
                json={"status": False, "message": "Internal server error"},
            )
        ),
    )
    with pytest.raises(PayoutProviderError) as exc:
        provider.initiate_transfer(
            amount_minor=10000,
            recipient_code="RCP_test",
            reference="paysplit_test_reference_005",
            reason="PaySplit beneficiary payout",
            currency_code="NGN",
        )
    provider.close()
    assert exc.value.code == "provider_outcome_unknown"
    assert exc.value.retryable is False


def test_paystack_creates_nuban_recipient_and_returns_recipient_code():
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/transferrecipient"
        payload = __import__("json").loads(request.content)
        assert payload == {
            "type": "nuban",
            "name": "Ada Example",
            "account_number": "0123456789",
            "bank_code": "058",
            "currency": "NGN",
        }
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": {
                    "recipient_code": "RCP_test_123",
                    "name": "Ada Example",
                },
            },
        )

    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(handler),
    )
    recipient = provider.create_recipient(
        name="Ada Example",
        account_number="0123456789",
        bank_code="058",
        currency_code="NGN",
    )
    provider.close()

    assert recipient.recipient_code == "RCP_test_123"
    assert recipient.account_number_last4 == "6789"
    assert recipient.bank_code == "058"


def test_paystack_recipient_creation_server_error_is_unknown():
    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                500,
                json={"status": False, "message": "Internal server error"},
            )
        ),
    )
    with pytest.raises(PayoutProviderError) as exc:
        provider.create_recipient(
            name="Ada Example",
            account_number="0123456789",
            bank_code="058",
            currency_code="NGN",
        )
    provider.close()
    assert exc.value.code == "provider_outcome_unknown"
    assert exc.value.retryable is False


def test_paystack_recipient_success_response_without_code_is_unknown():
    provider = PaystackProvider(
        secret_key="sk_test_example",
        base_url="https://api.paystack.co",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={"status": True, "data": {"name": "Ada Example"}},
            )
        ),
    )
    with pytest.raises(PayoutProviderError) as exc:
        provider.create_recipient(
            name="Ada Example",
            account_number="0123456789",
            bank_code="058",
            currency_code="NGN",
        )
    provider.close()
    assert exc.value.code == "provider_outcome_unknown"
    assert exc.value.retryable is False
