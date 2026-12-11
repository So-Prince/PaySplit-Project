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


def test_hepaid_provider_creates_transfer_with_resolved_recipient_and_idempotency():
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/v1/transfers"
        assert request.headers["Idempotency-Key"] == "payout-attempt-1"
        payload = __import__("json").loads(request.content)
        assert payload["amount"] == 125000
        assert payload["recipient"] == {
            "bankCode": "058", "accountNumber": "0123456789",
            "accountName": "ADA EXAMPLE",
        }
        assert payload["narration"] == "Monthly salary split"
        return httpx.Response(200, json={
            "success": True,
            "data": {
                "id": "hepaid-transfer-id", "reference": "payout_1",
                "status": "Pending", "amount": 125000, "currency": "NGN",
                "fee": 250, "recipient": payload["recipient"],
            },
            "error": None,
        })

    client = HePaidClient(
        secret_key="hp_test_sk_unit_test_only",
        transport=httpx.MockTransport(handler),
    )
    provider = HePaidPayoutDirectoryProvider(client=client)
    try:
        transfer = provider.initiate_transfer(
            amount_minor=125000, reference="payout_1",
            reason="Monthly salary split", currency_code="NGN",
            bank_code="058", account_number="0123456789",
            account_name="ADA EXAMPLE", idempotency_key="payout-attempt-1",
        )
        assert transfer.status == "pending"
        assert transfer.provider_code == "hepaid-transfer-id"
        assert transfer.fee_minor == 250
    finally:
        provider.close()
