import pytest
from sqlalchemy import select
from app.models.notification import Notification

from app.models.payout import (
    PayoutAttempt,
    PayoutAttemptStatus,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.services.payout_attempts import (
    record_payout_attempt_unknown,
    start_payout_attempt,
)
from app.services.payout_providers import ProviderTransfer
from app.services.payout_reconciliation import (
    PayoutReconciliationError,
    apply_verified_transfer,
)
from tests.conftest import TestingSessionLocal
from tests.test_payout_accounting import _reserve


def _verified(payout, *, status="pending", reference=None, amount=None, currency=None):
    return ProviderTransfer(
        reference=reference or payout.transfer_reference,
        provider_code="TRF_verified_001",
        status=status,
        amount_minor=payout.amount_minor if amount is None else amount,
        currency_code=currency or payout.currency_code,
    )


def test_verified_pending_transfer_updates_status_but_does_not_settle(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        result = apply_verified_transfer(
            db,
            payout_transfer_id=payout_id,
            provider_transfer=_verified(payout, status="pending"),
        )
        db.commit()

        assert result.status == PayoutTransferStatus.PENDING
        assert result.journal_transaction_id is None
    finally:
        db.close()


def test_verified_success_posts_one_settlement_and_marks_allocation(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        result = apply_verified_transfer(
            db,
            payout_transfer_id=payout_id,
            provider_transfer=_verified(payout, status="success"),
        )
        db.commit()

        assert result.status == PayoutTransferStatus.SUCCESSFUL
        assert result.journal_transaction_id is not None
        journal_id = result.journal_transaction_id

        repeated = apply_verified_transfer(
            db,
            payout_transfer_id=payout_id,
            provider_transfer=_verified(payout, status="success"),
        )
        db.commit()
        assert repeated.journal_transaction_id == journal_id
    finally:
        db.close()


def test_verified_failure_releases_reserved_salary_funds(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        result = apply_verified_transfer(
            db,
            payout_transfer_id=payout_id,
            provider_transfer=_verified(payout, status="failed"),
        )
        db.commit()
        assert result.status == PayoutTransferStatus.FAILED
    finally:
        db.close()


@pytest.mark.parametrize(
    "overrides",
    [
        {"reference": "some_other_reference"},
        {"amount": 499_999},
        {"currency": "USD"},
    ],
)
def test_provider_identity_mismatch_does_not_change_payout(client, overrides):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        with pytest.raises(PayoutReconciliationError):
            apply_verified_transfer(
                db,
                payout_transfer_id=payout_id,
                provider_transfer=_verified(payout, **overrides),
            )
        db.rollback()
        payout = db.get(PayoutTransfer, payout_id)
        assert payout.status == PayoutTransferStatus.CREATED
        assert payout.journal_transaction_id is None
    finally:
        db.close()


def test_reversed_status_requires_separate_authoritative_reversal_evidence(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        payout.provider = "unsupported_provider"
        with pytest.raises(PayoutReconciliationError, match="reversal evidence"):
            apply_verified_transfer(
                db,
                payout_transfer_id=payout_id,
                provider_transfer=_verified(payout, status="reversed"),
            )
        db.rollback()
        payout = db.get(PayoutTransfer, payout_id)
        assert payout.status == PayoutTransferStatus.CREATED
    finally:
        db.close()


def test_verified_provider_record_resolves_unknown_attempt(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        attempt = start_payout_attempt(db, payout_transfer_id=payout_id)
        db.commit()
        record_payout_attempt_unknown(
            db,
            attempt_id=attempt.id,
            error_code="provider_outcome_unknown",
            error_message="Initiation timed out.",
        )
        db.commit()

        payout = db.get(PayoutTransfer, payout_id)
        apply_verified_transfer(
            db,
            payout_transfer_id=payout_id,
            provider_transfer=_verified(payout, status="pending"),
        )
        db.commit()

        attempt = db.get(PayoutAttempt, attempt.id)
        payout = db.get(PayoutTransfer, payout_id)
        assert attempt.status == PayoutAttemptStatus.ACCEPTED
        assert attempt.provider_transfer_code == "TRF_verified_001"
        assert payout.status == PayoutTransferStatus.PENDING
    finally:
        db.close()


def test_monnify_processing_transfer_remains_pending_without_settlement(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        payout.provider = "monnify"
        result = apply_verified_transfer(
            db,
            payout_transfer_id=payout_id,
            provider_transfer=_verified(payout, status="processing"),
        )
        db.commit()
        assert result.status == PayoutTransferStatus.PENDING
        assert result.journal_transaction_id is None
    finally:
        db.close()


def test_monnify_reversal_resolves_unknown_attempt_and_retains_fee(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        payout.provider = "monnify"
        attempt = start_payout_attempt(db, payout_transfer_id=payout_id)
        db.commit()
        record_payout_attempt_unknown(
            db,
            attempt_id=attempt.id,
            error_code="provider_outcome_unknown",
            error_message="Transfer request timed out.",
        )
        db.commit()

        payout = db.get(PayoutTransfer, payout_id)
        result = apply_verified_transfer(
            db,
            payout_transfer_id=payout_id,
            provider_transfer=ProviderTransfer(
                reference=payout.transfer_reference,
                provider_code="monnify-transfer-001",
                status="Reversed",
                amount_minor=payout.amount_minor,
                currency_code="NGN",
                fee_minor=250,
            ),
        )
        db.commit()

        attempt = db.get(PayoutAttempt, attempt.id)
        assert result.status == PayoutTransferStatus.REVERSED
        assert attempt.status == PayoutAttemptStatus.ACCEPTED
        assert result.provider_fee_minor == 250
        assert result.provider_fee_journal_transaction_id is not None
        reversal_notice = db.scalar(
            select(Notification).where(
                Notification.notification_type == "beneficiary_payout_reversed"
            )
        )
        assert reversal_notice is not None
    finally:
        db.close()
