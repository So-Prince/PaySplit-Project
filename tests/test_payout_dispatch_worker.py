from app.services.payout_dispatch_worker import (
    PayoutDispatchWorkerError,
    process_payout_dispatch_outbox_item,
    run_payout_dispatch_batch,
)
from tests.conftest import TestingSessionLocal


class FakeProvider:
    name = "monnify"

    def __init__(self):
        self.calls = 0

    def initiate_transfer(self, **kwargs):
        self.calls += 1
        raise AssertionError("The disabled dispatch path must not call the provider.")


def test_dispatch_batch_does_not_claim_or_send_transfers_even_with_injected_provider(client):
    db = TestingSessionLocal()
    provider = FakeProvider()
    try:
        result = run_payout_dispatch_batch(
            db,
            provider=provider,
            config=type("UnsafeConfig", (), {
                "payout_provider": "monnify",
                "payout_live_enabled": True,
                "payout_funding_confirmed": True,
            })(),
        )
        assert result == {
            "claimed": 0,
            "accepted": 0,
            "rejected": 0,
            "needs_reconciliation": 0,
            "already_handled": 0,
            "failed": 0,
        }
        assert provider.calls == 0
    finally:
        db.close()


def test_single_dispatch_item_fails_closed(client):
    db = TestingSessionLocal()
    try:
        with __import__("pytest").raises(
            PayoutDispatchWorkerError,
            match="Monnify payout dispatch is disabled",
        ):
            process_payout_dispatch_outbox_item(
                db,
                outbox_event_id=999999,
                provider=FakeProvider(),
            )
    finally:
        db.close()
