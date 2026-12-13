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



def _sandbox_config():
    return type("SandboxConfig", (), {
        "payout_provider": "monnify",
        "payout_sandbox_dispatch_enabled": True,
        "monnify_env": "sandbox",
        "monnify_base_url": "https://sandbox.monnify.com",
        "app_env": "staging",
        "payout_live_enabled": False,
        "payout_funding_confirmed": False,
        "monnify_disbursement_account_number": "9999999999",
    })()


def test_sandbox_dispatch_sends_verified_beneficiary_and_leaves_otp_pending(client, monkeypatch):
    from sqlalchemy import select
    from app.models.payout import PayoutAttempt, PayoutAttemptStatus, PayoutTransfer, PayoutTransferStatus
    from app.services.payout_providers import ProviderTransfer
    from tests.test_payout_accounting import _reserve

    class SandboxProvider:
        name = "monnify"
        def __init__(self):
            self.calls = 0
        def get_balance_minor(self, *, currency_code):
            assert currency_code == "NGN"
            return 1_000_000
        def initiate_transfer(self, **kwargs):
            self.calls += 1
            assert kwargs["account_number"] == "0123456789"
            assert kwargs["account_name"] == "Test Recipient Account"
            assert kwargs["bank_code"] == "001"
            return ProviderTransfer(
                reference=kwargs["reference"], provider_code=None,
                status="otp", amount_minor=kwargs["amount_minor"],
                currency_code="NGN", fee_minor=1075,
            )

    monkeypatch.setattr("app.services.payout_dispatch_worker.decrypt_value", lambda _: "0123456789")
    db = TestingSessionLocal()
    provider = SandboxProvider()
    try:
        payout_id, _, _ = _reserve(db)
        result = run_payout_dispatch_batch(db, provider=provider, config=_sandbox_config())
        payout = db.get(PayoutTransfer, payout_id)
        attempt = db.scalar(select(PayoutAttempt).where(PayoutAttempt.payout_transfer_id == payout_id))
        assert result["accepted"] == 1
        assert provider.calls == 1
        assert payout.status == PayoutTransferStatus.PENDING
        assert attempt.status == PayoutAttemptStatus.ACCEPTED
        assert payout.journal_transaction_id is None
    finally:
        db.close()


def test_sandbox_dispatch_marks_uncertain_provider_outcome_without_retrying_post(client, monkeypatch):
    from sqlalchemy import select
    from app.models.payout import PayoutAttempt, PayoutAttemptStatus, PayoutTransfer, PayoutTransferStatus
    from app.services.payout_providers import PayoutProviderError
    from tests.test_payout_accounting import _reserve

    class UncertainProvider:
        name = "monnify"
        def get_balance_minor(self, *, currency_code):
            return 1_000_000
        def initiate_transfer(self, **kwargs):
            raise PayoutProviderError("Timeout", code="outcome_unknown", retryable=True)

    monkeypatch.setattr("app.services.payout_dispatch_worker.decrypt_value", lambda _: "0123456789")
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        result = run_payout_dispatch_batch(db, provider=UncertainProvider(), config=_sandbox_config())
        payout = db.get(PayoutTransfer, payout_id)
        attempt = db.scalar(select(PayoutAttempt).where(PayoutAttempt.payout_transfer_id == payout_id))
        assert result["needs_reconciliation"] == 1
        assert payout.status == PayoutTransferStatus.UNKNOWN
        assert attempt.status == PayoutAttemptStatus.UNKNOWN
    finally:
        db.close()



def test_sandbox_dispatch_releases_reserved_funds_if_beneficiary_snapshot_changed(client, monkeypatch):
    from app.models.destinations import Beneficiary
    from app.models.payout import PayoutTransfer, PayoutTransferStatus
    from app.services.ledger_balances import get_ledger_account_balance
    from tests.test_payout_accounting import _reserve

    monkeypatch.setattr("app.services.payout_dispatch_worker.decrypt_value", lambda _: "0123456789")
    db = TestingSessionLocal()
    try:
        payout_id, user_id, salary_ledger_id = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        beneficiary = db.get(Beneficiary, payout.beneficiary_id)
        beneficiary.bank_code = "999"
        db.commit()

        result = run_payout_dispatch_batch(
            db,
            provider=FakeProvider(),
            config=_sandbox_config(),
        )
        payout = db.get(PayoutTransfer, payout_id)
        balance = get_ledger_account_balance(db, salary_ledger_id, user_id=user_id)
        assert result["rejected"] == 1
        assert payout.status == PayoutTransferStatus.FAILED
        assert balance.balance_minor == 25_000_000
    finally:
        db.close()
