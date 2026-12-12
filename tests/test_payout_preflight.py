import pytest

from app.services.payout_providers import PayoutProviderError
from app.workers.payout_preflight import run_payout_preflight


class FakePayoutProvider:
    name = "test-provider"

    def __init__(self, balance=250000):
        self.balance = balance
        self.initiate_calls = 0

    def list_banks(self):
        return [{"code": "001", "name": "Test Bank"}]

    def get_balance_minor(self, *, currency_code):
        assert currency_code == "NGN"
        if isinstance(self.balance, Exception):
            raise self.balance
        return self.balance

    def initiate_transfer(self, **kwargs):
        self.initiate_calls += 1
        raise AssertionError("Preflight must never initiate a transfer.")


def test_preflight_is_read_only():
    provider = FakePayoutProvider()
    result = run_payout_preflight(provider=provider)
    assert result["status"] == "passed"
    assert result["money_moved"] is False
    assert result["checks"]["bank_directory_access"]["returned_bank_count"] == 1
    assert result["checks"]["ngn_balance_access"]["balance_minor"] == 250000
    assert provider.initiate_calls == 0


def test_preflight_does_not_hide_unexpected_balance_errors():
    provider = FakePayoutProvider(
        balance=PayoutProviderError("Provider authentication failed.", code="authentication_failed")
    )
    with pytest.raises(PayoutProviderError, match="authentication failed"):
        run_payout_preflight(provider=provider)
