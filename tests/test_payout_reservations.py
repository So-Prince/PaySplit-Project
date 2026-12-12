from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.models.destinations import Beneficiary, BeneficiaryCategory
from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import LedgerAccount, LedgerAccountType
from app.models.payout import (
    OutboxEvent,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.models.split_execution import (
    SplitAllocation,
    SplitAllocationStatus,
    SplitExecution,
    SplitExecutionStatus,
    SplitExecutionType,
)
from app.services.ledger_balances import get_ledger_account_balance
from app.services.payout_reservations import (
    PayoutReservationError,
    reserve_beneficiary_payout,
)
from tests.conftest import TestingSessionLocal
from tests.test_incoming_payments import make_event, make_owner, process


def _prepared_payout(db, *, amount_minor=500_000, verified=True):
    user, salary_account = make_owner(db)
    receipt, _ = process(db, make_event())
    execution = db.scalar(
        select(SplitExecution).where(
            SplitExecution.salary_receipt_transaction_id == receipt.journal_transaction_id,
            SplitExecution.execution_type == SplitExecutionType.AUTOMATIC,
        )
    )
    salary_ledger = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.salary_account_id == salary_account.id,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_SALARY,
        )
    )
    beneficiary = Beneficiary(
        user_id=user.id,
        name="Test Recipient",
        category=BeneficiaryCategory.FAMILY,
        bank_name="Test Bank",
        bank_code="001",
        payout_provider="paystack",
        provider_recipient_code="RCP_test_recipient",
        provider_recipient_status="provisioned" if verified else "not_created",
        account_verified_at=datetime.now(timezone.utc) if verified else None,
        account_number_encrypted="encrypted-placeholder",
        account_number_last4="9876",
        account_name="Test Recipient Account",
        narration="Family support",
        account_validation_status="verified" if verified else "not_integrated",
    )
    db.add(beneficiary)
    db.flush()

    allocation = SplitAllocation(
        split_execution_id=execution.id,
        split_rule_id=None,
        rule_name_snapshot="Family support",
        allocation_type_snapshot="fixed",
        allocation_value_snapshot=amount_minor / 100,
        priority_snapshot=1,
        destination_type="beneficiary",
        destination_id_snapshot=beneficiary.id,
        destination_name_snapshot=beneficiary.name,
        destination_category_snapshot="family",
        requested_minor=amount_minor,
        available_minor=25_000_000,
        allocated_minor=0,
        status=SplitAllocationStatus.SKIPPED,
        skip_reason="payout_provider_not_configured",
    )
    db.add(allocation)
    db.flush()
    return execution, allocation, beneficiary, salary_ledger


def test_reservation_posts_balanced_journal_and_queues_outbox(client):
    db = TestingSessionLocal()
    try:
        execution, allocation, beneficiary, salary_ledger = _prepared_payout(db)
        payout = reserve_beneficiary_payout(
            db,
            execution=execution,
            allocation=allocation,
            beneficiary=beneficiary,
            salary_ledger=salary_ledger,
        )
        db.commit()

        assert payout.status == PayoutTransferStatus.CREATED
        assert payout.reservation_journal_transaction_id is not None
        assert payout.journal_transaction_id is None
        assert allocation.status == SplitAllocationStatus.PENDING
        assert allocation.allocated_minor == 500_000
        assert allocation.journal_transaction_id == payout.reservation_journal_transaction_id
        assert execution.status == SplitExecutionStatus.PENDING
        assert execution.allocated_minor == 500_000
        assert execution.remaining_minor == 24_500_000

        journal = db.get(JournalTransaction, payout.reservation_journal_transaction_id)
        assert journal.status == JournalTransactionStatus.POSTED
        entries = db.scalars(
            select(LedgerEntry).where(
                LedgerEntry.journal_transaction_id == journal.id
            )
        ).all()
        assert len(entries) == 2
        assert sum(x.amount_minor for x in entries if x.direction == LedgerEntryDirection.DEBIT) == 500_000
        assert sum(x.amount_minor for x in entries if x.direction == LedgerEntryDirection.CREDIT) == 500_000

        salary_balance = get_ledger_account_balance(
            db, salary_ledger.id, user_id=execution.user_id
        )
        payable = db.scalar(
            select(LedgerAccount).where(
                LedgerAccount.account_type == LedgerAccountType.BENEFICIARY_PAYABLE,
                LedgerAccount.currency_code == "NGN",
            )
        )
        payable_balance = get_ledger_account_balance(db, payable.id)

        assert salary_balance.balance_minor == 24_500_000
        assert payable_balance.balance_minor == 500_000

        outbox = db.scalars(
            select(OutboxEvent).where(
                OutboxEvent.aggregate_id == str(payout.id)
            )
        ).all()
        assert len(outbox) == 1
        assert outbox[0].event_type == "payout.dispatch_requested"
        assert outbox[0].payload == {"payout_transfer_id": payout.id}
        assert "account_number" not in outbox[0].payload
    finally:
        db.close()


def test_reservation_is_idempotent_for_the_same_allocation(client):
    db = TestingSessionLocal()
    try:
        execution, allocation, beneficiary, salary_ledger = _prepared_payout(db)
        first = reserve_beneficiary_payout(
            db,
            execution=execution,
            allocation=allocation,
            beneficiary=beneficiary,
            salary_ledger=salary_ledger,
        )
        db.commit()

        second = reserve_beneficiary_payout(
            db,
            execution=execution,
            allocation=allocation,
            beneficiary=beneficiary,
            salary_ledger=salary_ledger,
        )
        db.commit()

        assert first.id == second.id
        assert db.query(PayoutTransfer).count() == 1
        assert db.query(OutboxEvent).filter(
            OutboxEvent.event_type == "payout.dispatch_requested",
        ).count() == 1
        assert db.query(JournalTransaction).filter(
            JournalTransaction.id == first.reservation_journal_transaction_id
        ).count() == 1
    finally:
        db.close()


def test_reservation_rejects_insufficient_salary_balance(client):
    db = TestingSessionLocal()
    try:
        execution, allocation, beneficiary, salary_ledger = _prepared_payout(
            db, amount_minor=30_000_000
        )
        with pytest.raises(PayoutReservationError, match="Insufficient"):
            reserve_beneficiary_payout(
                db,
                execution=execution,
                allocation=allocation,
                beneficiary=beneficiary,
                salary_ledger=salary_ledger,
            )
        db.rollback()

        assert db.query(PayoutTransfer).count() == 0
        assert db.query(OutboxEvent).filter(
            OutboxEvent.event_type == "payout.dispatch_requested",
        ).count() == 0
        assert db.query(JournalTransaction).filter(
            JournalTransaction.transaction_type
            == JournalTransactionType.ADJUSTMENT
        ).count() == 0
    finally:
        db.close()


def test_reservation_rejects_unverified_beneficiary(client):
    db = TestingSessionLocal()
    try:
        execution, allocation, beneficiary, salary_ledger = _prepared_payout(
            db, verified=False
        )
        with pytest.raises(PayoutReservationError, match="verified bank account"):
            reserve_beneficiary_payout(
                db,
                execution=execution,
                allocation=allocation,
                beneficiary=beneficiary,
                salary_ledger=salary_ledger,
            )
        db.rollback()
        assert db.query(PayoutTransfer).count() == 0
    finally:
        db.close()


def test_reservation_journal_failure_leaves_no_partial_payout(client, monkeypatch):
    import app.services.payout_reservations as reservation_service

    db = TestingSessionLocal()
    try:
        execution, allocation, beneficiary, salary_ledger = _prepared_payout(db)

        def fail_posting(*args, **kwargs):
            raise RuntimeError("Simulated ledger posting failure.")

        monkeypatch.setattr(
            reservation_service,
            "post_journal_transaction",
            fail_posting,
        )

        with pytest.raises(RuntimeError, match="Simulated"):
            reserve_beneficiary_payout(
                db,
                execution=execution,
                allocation=allocation,
                beneficiary=beneficiary,
                salary_ledger=salary_ledger,
            )
        db.rollback()

        assert db.query(PayoutTransfer).count() == 0
        assert db.query(OutboxEvent).filter(
            OutboxEvent.event_type == "payout.dispatch_requested",
        ).count() == 0
        assert db.query(LedgerAccount).filter(
            LedgerAccount.account_type == LedgerAccountType.BENEFICIARY_PAYABLE
        ).count() == 0
        assert db.query(JournalTransaction).filter(
            JournalTransaction.transaction_type == JournalTransactionType.ADJUSTMENT
        ).count() == 0
    finally:
        db.close()
