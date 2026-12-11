import json

import httpx
import pytest

from app.providers.salary_accounts.base import SalaryAccountProvisioningRequest
from app.providers.salary_accounts.paystack import (
    PaystackProviderError,
    PaystackSalaryAccountProvider,
)


def _request(**overrides):
    values = {
        "user_reference": "42",
        "idempotency_key": "paysplit-test-idempotency",
        "currency_code": "NGN",
        "email": "customer@example.com",
        "first_name": "Ada",
        "last_name": "Okafor",
        "phone_number": "+2348012345678",
        "bvn": "22222222222",
        "bank_account_number": "0111111111",
        "bank_code": "007",
        "consent_to_dva_identity_validation": True,
    }
    values.update(overrides)
    return SalaryAccountProvisioningRequest(**values)


def test_paystack_provider_creates_customer_then_validates_bank_account():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path == "/customer":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {"customer_code": "CUS_test_123"},
                },
            )
        if request.url.path == "/customer/CUS_test_123/identification":
            return httpx.Response(200, json={"status": True, "data": {}})
        return httpx.Response(404, json={"status": False})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = PaystackSalaryAccountProvider(
            secret_key="sk_test_example",
            client=client,
        )
        result = provider.request_salary_account(_request())

    assert result.provider_name == "paystack"
    assert result.status.value == "pending"
    assert result.provider_request_reference == "CUS_test_123"
    assert [call.url.path for call in calls] == [
        "/customer",
        "/customer/CUS_test_123/identification",
    ]

    validation_payload = json.loads(calls[1].content)
    assert validation_payload["type"] == "bank_account"
    assert validation_payload["bvn"] == "22222222222"
    assert validation_payload["account_number"] == "0111111111"
    assert validation_payload["bank_code"] == "007"


def test_paystack_provider_rejects_missing_consent_or_bank_details():
    provider = PaystackSalaryAccountProvider(
        secret_key="sk_test_example",
        client=httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(500)
        )),
    )
    with pytest.raises(PaystackProviderError):
        provider.request_salary_account(
            _request(consent_to_dva_identity_validation=False)
        )
    provider.client.close()


def test_paystack_validation_timeout_preserves_only_customer_reference():
    def handler(request):
        if request.url.path == "/customer":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {"customer_code": "CUS_uncertain_123"},
                },
            )
        raise httpx.ReadTimeout("simulated timeout", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = PaystackSalaryAccountProvider(
            secret_key="sk_test_example",
            client=client,
        )
        with pytest.raises(PaystackProviderError) as error:
            provider.request_salary_account(_request())

    assert error.value.provider_request_reference == "CUS_uncertain_123"
    assert "22222222222" not in str(error.value)
    assert "0111111111" not in str(error.value)



def test_paystack_provider_requests_dva_assignment_after_identification_success():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"status": True, "data": {"id": 987654}},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = PaystackSalaryAccountProvider(
            secret_key="sk_test_example",
            preferred_bank="test-bank",
            client=client,
        )
        result = provider.assign_dedicated_account(
            customer_code="CUS_test_assignment_001"
        )

    assert result["assignment_requested"] is True
    assert result["customer_code"] == "CUS_test_assignment_001"
    assert calls[0].url.path == "/dedicated_account"
    assert json.loads(calls[0].content) == {
        "customer": "CUS_test_assignment_001",
        "preferred_bank": "test-bank",
    }


def test_paystack_provider_rejects_invalid_customer_code_before_assignment():
    provider = PaystackSalaryAccountProvider(
        secret_key="sk_test_example",
        client=httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(500)
        )),
    )
    try:
        with pytest.raises(PaystackProviderError):
            provider.assign_dedicated_account(customer_code="not-a-customer")
    finally:
        provider.client.close()



def test_paystack_transaction_verification_uses_server_side_get_and_normalizes_dva_credit():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": {
                    "reference": "T123456789",
                    "status": "success",
                    "amount": 250000,
                    "currency": "NGN",
                    "customer": {"customer_code": "CUS_customer_001"},
                    "authorization": {
                        "channel": "dedicated_nuban",
                        "receiver_bank_account_number": "0123456789",
                    },
                    "paid_at": "2026-12-10T08:00:00.000Z",
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = PaystackSalaryAccountProvider(
            secret_key="sk_test_example",
            client=client,
        )
        result = provider.verify_transaction(reference="T123456789")

    assert calls[0].method == "GET"
    assert calls[0].url.path == "/transaction/verify/T123456789"
    assert result == {
        "reference": "T123456789",
        "amount_minor": 250000,
        "currency_code": "NGN",
        "customer_code": "CUS_customer_001",
        "receiver_account_number": "0123456789",
        "channel": "dedicated_nuban",
        "paid_at": "2026-12-10T08:00:00.000Z",
    }


def test_paystack_transaction_verification_rejects_non_dva_credit():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "status": True,
                "data": {
                    "reference": "T123456789",
                    "status": "success",
                    "amount": 250000,
                    "currency": "NGN",
                    "customer": {"customer_code": "CUS_customer_001"},
                    "authorization": {
                        "channel": "card",
                        "receiver_bank_account_number": "0123456789",
                    },
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = PaystackSalaryAccountProvider(
            secret_key="sk_test_example",
            client=client,
        )
        with pytest.raises(PaystackProviderError):
            provider.verify_transaction(reference="T123456789")
