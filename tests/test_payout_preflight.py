from app.workers.payout_preflight import run_payout_preflight


class FakePayoutProvider:
    name = "paystack"

    def __init__(self):
        self.initiate_calls = 0

    def list_banks(self):
        return [{"code": "001", "name": "Test Bank"}]

    def get_balance_minor(self, *, currency_code):
        assert currency_code == "NGN"
        return 250000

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
