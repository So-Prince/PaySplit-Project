import pytest

from app.models.payout import (
    PayoutAttempt,
    PayoutAttemptStatus,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.services.payout_attempts import (
    PayoutAttemptError,
    record_payout_attempt_accepted,
    record_payout_attempt_rejected,
    record_payout_attempt_unknown,
    start_payout_attempt,
)
from app.services.ledger_balances import get_ledger_account_balance
from app.models.ledger import LedgerAccount, LedgerAccountType
from tests.conftest import TestingSessionLocal
from tests.test_payout_accounting import _reserve


def _start(db):
    payout_id, user_id, salary_ledger_id = _reserve(db)
    attempt = start_payout_attempt(db, payout_transfer_id=payout_id)
    db.commit()
    return payout_id, user_id, salary_ledger_id, attempt.id


def test_start_attempt_persists_before_provider_call_and_is_unique(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _, attempt_id = _start(db)
        attempt = db.get(PayoutAttempt, attempt_id)
        payout = db.get(PayoutTransfer, payout_id)
        assert attempt.status == PayoutAttemptStatus.STARTED
        assert attempt.attempt_number == 1
        assert attempt.request_metadata == {
            "reference": payout.transfer_reference,
            "amount_minor": payout.amount_minor,
            "currency_code": payout.currency_code,
        }
        assert payout.status == PayoutTransferStatus.PROCESSING
        with pytest.raises(PayoutAttemptError, match="newly queued"):
            start_payout_attempt(db, payout_transfer_id=payout_id)
    finally:
        db.close()


def test_accepted_attempt_means_pending_not_successful(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _, attempt_id = _start(db)
        attempt = record_payout_attempt_accepted(
            db,
            attempt_id=attempt_id,
            provider_transfer_code="TRF_accepted",
            response_metadata={
                "reference": "safe-ref",
                "status": "pending",
                "account_number": "must-not-persist",
                "authorization": "must-not-persist",
            },
        )
        db.commit()
        payout = db.get(PayoutTransfer, payout_id)
        assert attempt.status == PayoutAttemptStatus.ACCEPTED
        assert attempt.response_metadata == {"reference": "safe-ref", "status": "pending"}
        assert payout.status == PayoutTransferStatus.PENDING
        assert payout.journal_transaction_id is None
    finally:
        db.close()


def test_unknown_attempt_blocks_retries_and_does_not_release_salary(client):
    db = TestingSessionLocal()
    try:
        payout_id, user_id, salary_ledger_id, attempt_id = _start(db)
        record_payout_attempt_unknown(
            db,
            attempt_id=attempt_id,
            error_code="provider_outcome_unknown",
            error_message="Network timeout; reconcile by reference.",
        )
        db.commit()
        payout = db.get(PayoutTransfer, payout_id)
        assert payout.status == PayoutTransferStatus.UNKNOWN
        assert payout.journal_transaction_id is None
        with pytest.raises(PayoutAttemptError, match="newly queued"):
            start_payout_attempt(db, payout_transfer_id=payout_id)
        balance = get_ledger_account_balance(db, salary_ledger_id, user_id=user_id)
        assert balance.balance_minor == 24_500_000
    finally:
        db.close()


def test_definitive_rejection_releases_reserved_salary(client):
    db = TestingSessionLocal()
    try:
        payout_id, user_id, salary_ledger_id, attempt_id = _start(db)
        attempt = record_payout_attempt_rejected(
            db,
            attempt_id=attempt_id,
            error_code="provider_rejected",
            error_message="Provider definitively rejected the transfer.",
        )
        db.commit()
        payout = db.get(PayoutTransfer, payout_id)
        assert attempt.status == PayoutAttemptStatus.REJECTED
        assert payout.status == PayoutTransferStatus.FAILED
        balance = get_ledger_account_balance(db, salary_ledger_id, user_id=user_id)
        assert balance.balance_minor == 25_000_000
        payable = db.query(LedgerAccount).filter(
            LedgerAccount.account_type == LedgerAccountType.BENEFICIARY_PAYABLE
        ).one()
        assert get_ledger_account_balance(db, payable.id).balance_minor == 0
    finally:
        db.close()


def test_attempt_cannot_transition_from_accepted_to_unknown(client):
    db = TestingSessionLocal()
    try:
        _, _, _, attempt_id = _start(db)
        record_payout_attempt_accepted(
            db, attempt_id=attempt_id, provider_transfer_code="TRF_accepted"
        )
        with pytest.raises(PayoutAttemptError, match="started attempt"):
            record_payout_attempt_unknown(
                db,
                attempt_id=attempt_id,
                error_code="late_timeout",
                error_message="Late timeout.",
            )
    finally:
        db.close()
