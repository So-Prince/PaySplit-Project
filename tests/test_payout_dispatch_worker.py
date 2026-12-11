from types import SimpleNamespace

from sqlalchemy import select

from app.models.payout import (
    OutboxEvent,
    OutboxEventStatus,
    PayoutAttempt,
    PayoutAttemptStatus,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.services.ledger_balances import get_ledger_account_balance
from app.services.payout_providers import ProviderTransfer, PayoutProviderError
from app.services.payout_dispatch_worker import run_payout_dispatch_batch
from app.services.payout_attempts import start_payout_attempt
from tests.conftest import TestingSessionLocal
from tests.test_payout_accounting import _reserve


class _DispatchProvider:
    name = "paystack"

    def __init__(self, *, transfer=None, error=None, unexpected=False):
        self.transfer = transfer
        self.error = error
        self.unexpected = unexpected
        self.calls = []

    def initiate_transfer(
        self, *, amount_minor, recipient_code, reference, reason, currency_code
    ):
        self.calls.append({
            "amount_minor": amount_minor,
            "recipient_code": recipient_code,
            "reference": reference,
            "reason": reason,
            "currency_code": currency_code,
        })
        if self.unexpected:
            raise RuntimeError("simulated transport interruption")
        if self.error:
            raise self.error
        return self.transfer


def _enabled_config():
    return SimpleNamespace(
        payout_provider="paystack",
        payout_live_enabled=True,
        payout_funding_confirmed=True,
        paystack_secret_key=object(),
        paystack_webhook_secret=object(),
    )


def _dispatch_event(db, payout_id):
    return db.scalar(
        select(OutboxEvent).where(
            OutboxEvent.event_type == "payout.dispatch_requested",
            OutboxEvent.aggregate_id == str(payout_id),
        )
    )


def test_dispatch_is_not_claimed_when_live_funding_gates_are_disabled(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        event = _dispatch_event(db, payout_id)
        provider = _DispatchProvider()

        result = run_payout_dispatch_batch(
            db,
            provider=provider,
            config=SimpleNamespace(
                payout_provider="paystack",
                payout_live_enabled=False,
                payout_funding_confirmed=False,
                paystack_secret_key=object(),
                paystack_webhook_secret=object(),
            ),
        )

        db.refresh(event)
        assert result["claimed"] == 0
        assert event.status == OutboxEventStatus.PENDING
        assert event.attempts == 0
        assert provider.calls == []
    finally:
        db.close()


def test_dispatch_persists_attempt_and_acceptance_without_settling(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        event = _dispatch_event(db, payout_id)
        provider = _DispatchProvider(
            transfer=ProviderTransfer(
                reference=payout.transfer_reference,
                provider_code="TRF_dispatch_accepted",
                status="pending",
                amount_minor=payout.amount_minor,
                currency_code=payout.currency_code,
            )
        )

        result = run_payout_dispatch_batch(
            db, provider=provider, config=_enabled_config()
        )

        db.refresh(payout)
        db.refresh(event)
        attempt = db.scalar(
            select(PayoutAttempt).where(
                PayoutAttempt.payout_transfer_id == payout_id
            )
        )
        assert result["accepted"] == 1
        assert result["claimed"] == 1
        assert payout.status == PayoutTransferStatus.PENDING
        assert payout.journal_transaction_id is None
        assert attempt.status == PayoutAttemptStatus.ACCEPTED
        assert attempt.provider_transfer_code == "TRF_dispatch_accepted"
        assert event.status == OutboxEventStatus.COMPLETED
        assert len(provider.calls) == 1
        assert provider.calls[0]["recipient_code"] == "RCP_test_recipient"
    finally:
        db.close()


def test_definitive_provider_rejection_releases_reserved_salary(client):
    db = TestingSessionLocal()
    try:
        payout_id, user_id, salary_ledger_id = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        provider = _DispatchProvider(
            error=PayoutProviderError(
                "Provider rejected transfer.", code="provider_rejected"
            )
        )

        result = run_payout_dispatch_batch(
            db, provider=provider, config=_enabled_config()
        )

        db.refresh(payout)
        balance = get_ledger_account_balance(
            db, salary_ledger_id, user_id=user_id
        )
        attempt = db.scalar(
            select(PayoutAttempt).where(
                PayoutAttempt.payout_transfer_id == payout_id
            )
        )
        assert result["rejected"] == 1
        assert payout.status == PayoutTransferStatus.FAILED
        assert attempt.status == PayoutAttemptStatus.REJECTED
        assert balance.balance_minor == 25_000_000
    finally:
        db.close()


def test_ambiguous_provider_outcome_is_not_released_or_retried(client):
    db = TestingSessionLocal()
    try:
        payout_id, user_id, salary_ledger_id = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        provider = _DispatchProvider(
            error=PayoutProviderError(
                "Provider outcome unknown.",
                code="provider_outcome_unknown",
                retryable=False,
            )
        )

        result = run_payout_dispatch_batch(
            db, provider=provider, config=_enabled_config()
        )

        db.refresh(payout)
        attempt = db.scalar(
            select(PayoutAttempt).where(
                PayoutAttempt.payout_transfer_id == payout_id
            )
        )
        balance = get_ledger_account_balance(
            db, salary_ledger_id, user_id=user_id
        )
        assert result["needs_reconciliation"] == 1
        assert payout.status == PayoutTransferStatus.UNKNOWN
        assert attempt.status == PayoutAttemptStatus.UNKNOWN
        assert balance.balance_minor == 24_500_000
        assert len(provider.calls) == 1
    finally:
        db.close()


def test_worker_recovery_marks_interrupted_started_attempt_unknown_without_second_post(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        event = _dispatch_event(db, payout_id)
        attempt = start_payout_attempt(db, payout_transfer_id=payout_id)
        db.commit()
        provider = _DispatchProvider()

        result = run_payout_dispatch_batch(
            db, provider=provider, config=_enabled_config()
        )

        db.refresh(payout)
        db.refresh(event)
        db.refresh(attempt)
        assert result["needs_reconciliation"] == 1
        assert payout.status == PayoutTransferStatus.UNKNOWN
        assert attempt.status == PayoutAttemptStatus.UNKNOWN
        assert event.status == OutboxEventStatus.COMPLETED
        assert provider.calls == []
    finally:
        db.close()


def test_initiation_response_mismatch_is_unknown_not_successful(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        provider = _DispatchProvider(
            transfer=ProviderTransfer(
                reference=payout.transfer_reference,
                provider_code="TRF_mismatch",
                status="pending",
                amount_minor=payout.amount_minor + 100,
                currency_code=payout.currency_code,
            )
        )

        result = run_payout_dispatch_batch(
            db, provider=provider, config=_enabled_config()
        )

        db.refresh(payout)
        attempt = db.scalar(
            select(PayoutAttempt).where(
                PayoutAttempt.payout_transfer_id == payout_id
            )
        )
        assert result["needs_reconciliation"] == 1
        assert payout.status == PayoutTransferStatus.UNKNOWN
        assert attempt.status == PayoutAttemptStatus.UNKNOWN
        assert payout.journal_transaction_id is None
    finally:
        db.close()
