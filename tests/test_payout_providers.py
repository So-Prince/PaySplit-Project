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
    assert "No payout provider is enabled" in str(exc.value)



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


def test_monnify_initiates_sandbox_transfer_with_verified_beneficiary(monkeypatch):
    monkeypatch.setattr("app.services.payout_providers.settings.monnify_disbursement_account_number", "9999999999")

    class FakeClient:
        def initiate_single_transfer(self, **kwargs):
            assert kwargs["amount"] == "100.00"
            assert kwargs["reference"] == "paysplit_transfer_reference_01"
            assert kwargs["destination_account_number"] == "0123456789"
            assert kwargs["destination_account_name"] == "Ada Example"
            assert kwargs["destination_bank_code"] == "058"
            assert kwargs["source_account_number"] == "9999999999"
            return {
                "reference": kwargs["reference"],
                "amount": "100.00",
                "currency": "NGN",
                "status": "PENDING_AUTHORIZATION",
                "totalFee": "10.75",
            }

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    result = provider.initiate_transfer(
        amount_minor=10000,
        reference="paysplit_transfer_reference_01",
        recipient_code="not-used",
        reason="PaySplit",
        currency_code="NGN",
        account_number="0123456789",
        account_name="Ada Example",
        bank_code="058",
    )
    assert result.status == "otp"
    assert result.amount_minor == 10000
    assert result.fee_minor == 1075


def test_monnify_authorizes_transfer_with_otp_without_persisting_code():
    class FakeClient:
        def validate_single_transfer_otp(self, *, reference, authorization_code):
            assert reference == "paysplit_transfer_reference_01"
            assert authorization_code == "654321"
            return {
                "reference": reference,
                "amount": "100.00",
                "currency": "NGN",
                "status": "PENDING",
                "transactionReference": "MFDS-TEST-001",
            }

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    result = provider.authorize_transfer(
        reference="paysplit_transfer_reference_01",
        authorization_code="654321",
    )
    assert result.status == "pending"
    assert result.provider_code == "MFDS-TEST-001"



def test_monnify_transfer_status_is_read_only_and_maps_otp_state():
    class FakeClient:
        def get_single_transfer_summary(self, *, reference):
            return {
                "reference": reference,
                "transactionReference": "MFDS-TEST-123",
                "status": "PENDING_AUTHORIZATION",
                "amount": "125.00",
                "fee": "10.75",
                "currency": "NGN",
            }

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    result = provider.verify_transfer(reference="paysplit-transfer-123")
    assert result.reference == "paysplit-transfer-123"
    assert result.provider_code == "MFDS-TEST-123"
    assert result.status == "otp"
    assert result.amount_minor == 12500
    assert result.fee_minor == 1075


def test_monnify_transfer_status_rejects_reference_mismatch():
    class FakeClient:
        def get_single_transfer_summary(self, *, reference):
            return {
                "reference": "different-reference",
                "status": "SUCCESS",
                "amount": "125.00",
                "fee": "0.00",
                "currency": "NGN",
            }

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    with pytest.raises(PayoutProviderError) as exc:
        provider.verify_transfer(reference="paysplit-transfer-123")
    assert exc.value.code == "invalid_transfer_response"


def test_monnify_wallet_balance_requires_explicit_source_account(monkeypatch):
    monkeypatch.setattr(
        "app.services.payout_providers.settings.monnify_disbursement_account_number",
        None,
    )
    provider = MonnifyPayoutProvider(client=type("FakeClient", (), {"close": lambda self: None})())
    with pytest.raises(PayoutProviderError) as exc:
        provider.get_balance_minor(currency_code="NGN")
    assert exc.value.code == "payout_balance_unavailable"


def test_monnify_wallet_balance_converts_naira_to_kobo(monkeypatch):
    monkeypatch.setattr(
        "app.services.payout_providers.settings.monnify_disbursement_account_number",
        "1234567890",
    )

    class FakeClient:
        def get_disbursement_wallet_balance(self, *, account_number):
            assert account_number == "1234567890"
            return {"availableBalance": "1234.56"}

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    assert provider.get_balance_minor(currency_code="NGN") == 123456



def test_monnify_reversal_does_not_reuse_original_transfer_reference():
    class FakeClient:
        def get_single_transfer_summary(self, *, reference):
            return {
                "reference": reference,
                "transactionReference": "MFDS-ORIGINAL-TRANSFER",
                "status": "REVERSED",
                "amount": "125.00",
                "fee": "0.00",
                "currency": "NGN",
            }

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    result = provider.verify_transfer(reference="paysplit-transfer-123")
    assert result.status == "reversed"
    assert result.provider_code is None



def test_monnify_resends_otp_only_for_the_requested_transfer():
    class FakeClient:
        def resend_single_transfer_otp(self, *, reference):
            assert reference == "paysplit_transfer_reference_01"
            return {"reference": reference, "status": "PENDING_AUTHORIZATION"}

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    provider.resend_transfer_otp(reference="paysplit_transfer_reference_01")


def test_monnify_otp_email_delivery_failure_is_not_mapped_as_authorized():
    class FakeClient:
        def get_single_transfer_summary(self, *, reference):
            return {
                "reference": reference,
                "status": "OTP_EMAIL_DISPATCH_FAILED",
                "amount": "100.00",
                "currency": "NGN",
                "fee": "0.00",
            }

        def close(self):
            pass

    provider = MonnifyPayoutProvider(client=FakeClient())
    result = provider.verify_transfer(reference="paysplit_transfer_reference_01")
    assert result.status == "otp_delivery_failed"
