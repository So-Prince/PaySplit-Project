import json

import httpx
import pytest

from app.providers.ninja_identity import NinjaIdentityProvider, NinjaProviderError


def test_ninja_hosted_link_uses_documented_api_contract():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            201,
            json={
                "id": "vs_sandbox123",
                "url": "https://www.ninja.ng/kyc/?t=one-time",
                "expires_at": "2026-12-13T12:00:00Z",
                "status": "pending",
                "sandbox": True,
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = NinjaIdentityProvider(
            secret_key="sk_sandbox_test",
            base_url="https://api.sandbox.ninja.boucloud.io",
            client=client,
        )
        result = provider.create_hosted_link(
            flow_id="vf_sandbox_nin",
            customer_name="James Bond",
            customer_email="james@example.test",
            customer_reference="ps-user-1-verification-1",
            first_name="James",
            last_name="Bond",
        )

    assert seen["url"] == (
        "https://api.sandbox.ninja.boucloud.io/api/flows/vf_sandbox_nin/links"
    )
    assert seen["authorization"] == "Bearer sk_sandbox_test"
    assert seen["payload"]["customer_ref"] == "ps-user-1-verification-1"
    assert seen["payload"]["values"] == {
        "first_name": "James",
        "last_name": "Bond",
    }
    assert result["verification_id"] == "vs_sandbox123"
    assert result["sandbox"] is True


def test_ninja_hosted_link_rejects_untrusted_redirect_host():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            201,
            json={
                "id": "vs_sandbox123",
                "url": "https://attacker.example/collect",
                "sandbox": True,
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = NinjaIdentityProvider(
            secret_key="sk_sandbox_test",
            base_url="https://api.sandbox.ninja.boucloud.io",
            client=client,
        )
        with pytest.raises(NinjaProviderError):
            provider.create_hosted_link(
                flow_id="vf_sandbox_nin",
                customer_name="James Bond",
                customer_email="james@example.test",
                customer_reference="ps-user-1-verification-1",
                first_name="James",
                last_name="Bond",
            )
