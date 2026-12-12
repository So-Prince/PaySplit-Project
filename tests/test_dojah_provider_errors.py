import httpx
import pytest

from app.providers.dojah_identity import DojahIdentityProvider, DojahProviderError


def _initiate(client):
    provider = DojahIdentityProvider(
        app_id="test-app",
        secret_key="test-secret",
        client=client,
    )
    return provider.initiate_verification(
        widget_id="test-widget",
        identity_type="bvn",
        first_name="Ada",
        last_name="Okafor",
        customer_reference="paysplit-1-1",
    )


def test_dojah_http_401_exposes_only_status_code():
    def handler(request):
        return httpx.Response(
            401,
            json={"message": "Unauthorized", "debug": "must not be exposed"},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DojahProviderError) as error:
            _initiate(client)

    assert error.value.status_code == 401
    assert error.value.provider_code is None
    assert "debug" not in str(error.value)
    assert "Unauthorized" not in str(error.value)
    assert "test-secret" not in str(error.value)


def test_dojah_http_403_captures_only_safe_code_and_request_id():
    def handler(request):
        return httpx.Response(
            403,
            headers={"x-request-id": "req_12345"},
            json={
                "code": "APP_ACCESS_DENIED",
                "message": "Private customer data must never be surfaced",
                "debug": "secret response content",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DojahProviderError) as error:
            _initiate(client)

    assert error.value.status_code == 403
    assert error.value.provider_code == "APP_ACCESS_DENIED"
    assert error.value.request_id == "req_12345"
    assert "Private customer" not in str(error.value)
    assert "secret response" not in str(error.value)
    assert "test-secret" not in str(error.value)


def test_dojah_rejects_unsafe_provider_code_and_request_id():
    def handler(request):
        return httpx.Response(
            403,
            headers={"x-request-id": "customer@email.test"},
            json={"code": "Access denied: customer 123"},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DojahProviderError) as error:
            _initiate(client)

    assert error.value.status_code == 403
    assert error.value.provider_code is None
    assert error.value.request_id is None
