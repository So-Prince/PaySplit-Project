import httpx

from app.providers.hepaid import HePaidClient
from app.services.payout_providers import HePaidPayoutDirectoryProvider


def test_hepaid_directory_provider_maps_bank_directory():
    def handler(request):
        assert request.url.path == "/v1/banks"
        assert request.url.params["currency"] == "NGN"
        return httpx.Response(200, json={
            "success": True,
            "data": [{"code": "044", "name": "Access Bank", "logoUrl": None}],
            "error": None,
        })

    client = HePaidClient(
        secret_key="hp_test_sk_unit_test_only",
        transport=httpx.MockTransport(handler),
    )
    provider = HePaidPayoutDirectoryProvider(client=client)
    try:
        assert provider.list_banks() == [
            {"code": "044", "name": "Access Bank", "logoUrl": None}
        ]
    finally:
        provider.close()


def test_hepaid_directory_provider_resolves_verified_account():
    def handler(request):
        assert request.url.path == "/v1/banks/resolve"
        return httpx.Response(200, json={
            "success": True,
            "data": {
                "bankCode": "058", "accountNumber": "0123456789",
                "accountName": "Ada Example", "bankName": "GTBank",
            },
            "error": None,
        })

    client = HePaidClient(
        secret_key="hp_test_sk_unit_test_only",
        transport=httpx.MockTransport(handler),
    )
    provider = HePaidPayoutDirectoryProvider(client=client)
    try:
        result = provider.resolve_account(
            account_number="0123456789", bank_code="058"
        )
        assert result.account_name == "Ada Example"
        assert result.account_number == "0123456789"
        assert result.bank_code == "058"
    finally:
        provider.close()
