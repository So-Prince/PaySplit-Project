import pytest

from app.services.payout_providers import (
    MonnifyPayoutProvider,
    PayoutProviderError,
    get_payout_provider,
)


def test_payout_dispatch_fails_closed_until_monnify_adapter_is_accepted():
    with pytest.raises(PayoutProviderError) as exc:
        get_payout_provider()
    assert exc.value.code == "provider_not_configured"
    assert exc.value.retryable is False
    assert "Monnify payout dispatch is not enabled" in str(exc.value)



def test_monnify_name_enquiry_returns_verified_account_details():
    class FakeClient:
        def validate_bank_account(self, *, account_number, bank_code):
            assert account_number == "0123456789"
            assert bank_code == "058"
            return {
                "accountNumber": account_number,
                "accountName": "Ada Example",
                "bankCode": bank_code,
                "bankName": "GTBank",
            }

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    result = provider.resolve_account(
        account_number="0123456789",
        bank_code="058",
    )
    assert result.account_name == "Ada Example"
    assert result.account_number == "0123456789"
    assert result.bank_code == "058"


def test_monnify_name_enquiry_rejects_mismatched_response():
    class FakeClient:
        def validate_bank_account(self, **kwargs):
            return {
                "accountNumber": "9999999999",
                "accountName": "Unexpected Account",
                "bankCode": "058",
            }

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    with pytest.raises(PayoutProviderError) as exc:
        provider.resolve_account(
            account_number="0123456789",
            bank_code="058",
        )
    assert exc.value.code == "account_verification_failed"


def test_monnify_disbursement_adapter_stays_disabled():
    provider = MonnifyPayoutProvider(client=type("FakeClient", (), {"close": lambda self: None})())
    with pytest.raises(PayoutProviderError) as exc:
        provider.initiate_transfer(
            amount_minor=10000,
            reference="paysplit_transfer_reference_01",
            recipient_code="not-used",
            reason="PaySplit",
            currency_code="NGN",
        )
    assert exc.value.code == "payout_dispatch_disabled"
