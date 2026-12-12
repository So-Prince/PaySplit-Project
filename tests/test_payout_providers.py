import pytest

from app.services.payout_providers import PayoutProviderError, get_payout_provider


def test_payout_dispatch_fails_closed_until_monnify_adapter_is_accepted():
    with pytest.raises(PayoutProviderError) as exc:
        get_payout_provider()
    assert exc.value.code == "provider_not_configured"
    assert exc.value.retryable is False
    assert "Monnify payout dispatch is not enabled" in str(exc.value)
