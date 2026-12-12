import httpx
import pytest

from app.providers.dojah_identity import DojahIdentityProvider, DojahProviderError


def test_bvn_lookup_uses_documented_sandbox_endpoint_and_headers():
    seen = {}
    def handler(request):
        seen['url'] = str(request.url)
        seen['authorization'] = request.headers.get('Authorization')
        seen['app_id'] = request.headers.get('AppId')
        return httpx.Response(200, json={'entity': {'first_name': 'ADA', 'last_name': 'OKAFOR', 'uuid': 'sandbox-ref'}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = DojahIdentityProvider(app_id='sandbox-app', secret_key='sandbox-secret', client=client)
        result = provider.verify_bvn(bvn='22222222222')
    assert seen['url'] == 'https://sandbox.dojah.io/api/v1/kyc/bvn?bvn=22222222222'
    assert seen['authorization'] == 'sandbox-secret'
    assert seen['app_id'] == 'sandbox-app'
    assert result['first_name'] == 'ADA'
    assert result['last_name'] == 'OKAFOR'
    assert result['sandbox'] is True


@pytest.mark.parametrize('value', ['123', 'abcdefghijk', '12345678901x', ''])
def test_bvn_lookup_rejects_invalid_bvn_before_network(value):
    provider = DojahIdentityProvider(app_id='sandbox-app', secret_key='sandbox-secret')
    with pytest.raises(ValueError):
        provider.verify_bvn(bvn=value)


def test_bvn_lookup_sanitizes_provider_errors():
    def handler(request):
        return httpx.Response(403, headers={'x-request-id': 'dojah_req_123'}, json={'code': 'APP_ACCESS_DENIED', 'message': 'private provider details'})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = DojahIdentityProvider(app_id='sandbox-app', secret_key='sandbox-secret', client=client)
        with pytest.raises(DojahProviderError) as caught:
            provider.verify_bvn(bvn='22222222222')
    assert caught.value.status_code == 403
    assert caught.value.provider_code == 'APP_ACCESS_DENIED'
    assert caught.value.request_id == 'dojah_req_123'
    assert 'private provider details' not in str(caught.value)
