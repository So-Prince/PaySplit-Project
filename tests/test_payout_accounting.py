import pytest
from sqlalchemy import select

from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import LedgerAccount, LedgerAccountType
from app.models.payout import PayoutTransferStatus, OutboxEvent
from app.models.notification import Notification
from app.services.email_outbox import NOTIFICATION_EMAIL_EVENT
from app.models.split_execution import (
    SplitAllocation,
    SplitAllocationStatus,
    SplitExecution,
    SplitExecutionStatus,
)
from app.services.ledger_balances import get_ledger_account_balance
from app.services.payout_accounting import (
    PayoutAccountingError,
    fail_reserved_payout,
    reverse_successful_payout,
    settle_successful_payout,
)
from tests.conftest import TestingSessionLocal
from tests.test_payout_reservations import _prepared_payout
from app.services.payout_reservations import reserve_beneficiary_payout


def _reserve(db):
    execution, allocation, beneficiary, salary_ledger = _prepared_payout(db)
    payout = reserve_beneficiary_payout(
        db,
        execution=execution,
        allocation=allocation,
        beneficiary=beneficiary,
        salary_ledger=salary_ledger,
    )
    db.commit()
    return payout.id, execution.user_id, salary_ledger.id


def test_successful_payout_posts_settlement_once(client):
    db = TestingSessionLocal()
    try:
        payout_id, user_id, salary_ledger_id = _reserve(db)
        payout = settle_successful_payout(
            db, payout_transfer_id=payout_id, provider_transfer_code="TRF_test"
        )
        db.commit()

        assert payout.status == PayoutTransferStatus.SUCCESSFUL
        assert payout.journal_transaction_id is not None
        successful_notice = db.scalar(select(Notification).where(
            Notification.user_id == user_id,
            Notification.notification_type == "beneficiary_payout_successful",
        ))
        assert successful_notice is not None
        assert successful_notice.data["account_number_last4"] == "9876"
        assert db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_type == NOTIFICATION_EMAIL_EVENT,
            OutboxEvent.payload["template"].as_string() == "beneficiary_payout_successful",
            OutboxEvent.aggregate_id == f"user:{user_id}",
        )) is not None
        settlement = db.get(JournalTransaction, payout.journal_transaction_id)
        assert settlement.status == JournalTransactionStatus.POSTED
        entries = db.scalars(
            select(LedgerEntry).where(
                LedgerEntry.journal_transaction_id == settlement.id
            )
        ).all()
        assert len(entries) == 2
        assert sum(e.amount_minor for e in entries if e.direction == LedgerEntryDirection.DEBIT) == 500_000
        assert sum(e.amount_minor for e in entries if e.direction == LedgerEntryDirection.CREDIT) == 500_000

        allocation = db.get(SplitAllocation, payout.split_allocation_id)
        assert allocation.status == SplitAllocationStatus.ALLOCATED
        execution = db.get(SplitExecution, payout.split_execution_id)
        assert execution.status == SplitExecutionStatus.SUCCESSFUL
        assert execution.allocated_minor == 500_000
        assert execution.remaining_minor == 24_500_000
        first_journal_id = settlement.id
        repeated = settle_successful_payout(db, payout_transfer_id=payout_id)
        db.commit()
        assert repeated.journal_transaction_id == first_journal_id
        assert db.query(JournalTransaction).filter(
            JournalTransaction.idempotency_scope == "beneficiary_payout_settlement"
        ).count() == 1
        balance = get_ledger_account_balance(db, salary_ledger_id, user_id=user_id)
        assert balance.balance_minor == 24_500_000
    finally:
        db.close()


def test_definitive_failure_reverses_reservation_and_restores_salary(client):
    db = TestingSessionLocal()
    try:
        payout_id, user_id, salary_ledger_id = _reserve(db)
        payout = fail_reserved_payout(
            db,
            payout_transfer_id=payout_id,
            failure_code="transfer_failed",
            failure_message="Provider confirmed failure.",
        )
        db.commit()

        assert payout.status == PayoutTransferStatus.FAILED
        failed_notice = db.scalar(select(Notification).where(
            Notification.user_id == user_id,
            Notification.notification_type == "beneficiary_payout_failed",
        ))
        assert failed_notice is not None
        assert db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_type == NOTIFICATION_EMAIL_EVENT,
            OutboxEvent.payload["template"].as_string() == "beneficiary_payout_failed",
            OutboxEvent.aggregate_id == f"user:{user_id}",
        )) is not None
        execution = db.get(SplitExecution, payout.split_execution_id)
        assert execution.status == SplitExecutionStatus.FAILED
        assert execution.allocated_minor == 0
        assert execution.remaining_minor == 25_000_000
        balance = get_ledger_account_balance(db, salary_ledger_id, user_id=user_id)
        assert balance.balance_minor == 25_000_000
        payable = db.scalar(
            select(LedgerAccount).where(
                LedgerAccount.account_type == LedgerAccountType.BENEFICIARY_PAYABLE
            )
        )
        assert get_ledger_account_balance(db, payable.id).balance_minor == 0
        assert db.query(JournalTransaction).filter(
            JournalTransaction.reversal_of_id == payout.reservation_journal_transaction_id
        ).count() == 1
        assert fail_reserved_payout(
            db,
            payout_transfer_id=payout_id,
            failure_code="transfer_failed",
            failure_message="Repeated callback.",
        ).status == PayoutTransferStatus.FAILED
    finally:
        db.close()


def test_provider_reversal_restores_salary_after_successful_settlement(client):
    db = TestingSessionLocal()
    try:
        payout_id, user_id, salary_ledger_id = _reserve(db)
        settle_successful_payout(db, payout_transfer_id=payout_id)
        db.commit()

        payout = reverse_successful_payout(
            db,
            payout_transfer_id=payout_id,
            provider_reversal_reference="REV_test_001",
        )
        db.commit()

        assert payout.status == PayoutTransferStatus.REVERSED
        assert payout.provider_reversal_reference == "REV_test_001"
        reversed_notice = db.scalar(select(Notification).where(
            Notification.user_id == user_id,
            Notification.notification_type == "beneficiary_payout_reversed",
        ))
        assert reversed_notice is not None
        repeated = reverse_successful_payout(
            db,
            payout_transfer_id=payout_id,
            provider_reversal_reference="REV_test_001",
        )
        assert repeated.provider_reversal_reference == "REV_test_001"
        with pytest.raises(PayoutAccountingError, match="different provider reference"):
            reverse_successful_payout(
                db,
                payout_transfer_id=payout_id,
                provider_reversal_reference="REV_different_002",
            )
        execution = db.get(SplitExecution, payout.split_execution_id)
        assert execution.status == SplitExecutionStatus.FAILED
        assert execution.allocated_minor == 0
        assert execution.remaining_minor == 25_000_000
        balance = get_ledger_account_balance(db, salary_ledger_id, user_id=user_id)
        assert balance.balance_minor == 25_000_000
        payable = db.scalar(
            select(LedgerAccount).where(
                LedgerAccount.account_type == LedgerAccountType.BENEFICIARY_PAYABLE
            )
        )
        assert get_ledger_account_balance(db, payable.id).balance_minor == 0
        assert db.query(JournalTransaction).filter(
            JournalTransaction.reversal_of_id.is_not(None)
        ).count() == 2
    finally:
        db.close()


def test_successful_payout_cannot_be_failed(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        settle_successful_payout(db, payout_transfer_id=payout_id)
        db.commit()
        with pytest.raises(PayoutAccountingError, match="successful payout"):
            fail_reserved_payout(
                db,
                payout_transfer_id=payout_id,
                failure_code="late_failure",
                failure_message="Invalid late status.",
            )
        db.rollback()
    finally:
        db.close()


def test_monnify_success_books_provider_fee_and_reversal_retains_it(client):
    db = TestingSessionLocal()
    try:
        execution, allocation, beneficiary, salary_ledger = _prepared_payout(db)
        beneficiary.payout_provider = "monnify"
        beneficiary.provider_recipient_status = "not_required"
        beneficiary.provider_recipient_code = None
        payout = reserve_beneficiary_payout(
            db, execution=execution, allocation=allocation,
            beneficiary=beneficiary, salary_ledger=salary_ledger,
        )
        db.commit()

        payout = settle_successful_payout(
            db, payout_transfer_id=payout.id,
            provider_transfer_code="monnify-transfer-id",
            provider_fee_minor=250,
        )
        db.commit()
        assert payout.provider_fee_minor == 250
        assert payout.provider_fee_journal_transaction_id is not None
        fee_journal = db.get(JournalTransaction, payout.provider_fee_journal_transaction_id)
        assert fee_journal.status == JournalTransactionStatus.POSTED
        fee_entries = db.scalars(select(LedgerEntry).where(
            LedgerEntry.journal_transaction_id == fee_journal.id
        )).all()
        assert len(fee_entries) == 2
        expense = db.scalar(select(LedgerAccount).where(
            LedgerAccount.account_type == LedgerAccountType.PROVIDER_FEE_EXPENSE
        ))
        assert expense is not None
        assert get_ledger_account_balance(db, expense.id).balance_minor == 250

        payout = reverse_successful_payout(
            db, payout_transfer_id=payout.id,
            provider_reversal_reference="monnify-transfer-id",
        )
        db.commit()
        assert payout.status == PayoutTransferStatus.REVERSED
        assert payout.provider_fee_journal_transaction_id == fee_journal.id
        assert fee_journal.status == JournalTransactionStatus.POSTED
        assert get_ledger_account_balance(db, expense.id).balance_minor == 250
        assert get_ledger_account_balance(db, salary_ledger.id, user_id=execution.user_id).balance_minor == 25_000_000
    finally:
        db.close()
