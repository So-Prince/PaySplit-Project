import httpx
import pytest

from app.providers.dojah_identity import DojahIdentityProvider, DojahProviderError


def test_dojah_http_401_exposes_only_status_code():
    def handler(request):
        return httpx.Response(
            401,
            json={"message": "Unauthorized", "debug": "must not be exposed"},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = DojahIdentityProvider(
            app_id="test-app",
            secret_key="test-secret",
            client=client,
        )
        with pytest.raises(DojahProviderError) as error:
            provider.initiate_verification(
                widget_id="test-widget",
                identity_type="bvn",
                first_name="Ada",
                last_name="Okafor",
                customer_reference="paysplit-1-1",
            )

    assert error.value.status_code == 401
    assert "debug" not in str(error.value)
    assert "Unauthorized" not in str(error.value)
    assert "test-secret" not in str(error.value)
