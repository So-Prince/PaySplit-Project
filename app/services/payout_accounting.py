from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import (
    LedgerAccount,
    LedgerAccountScope,
    LedgerAccountStatus,
    LedgerAccountType,
    LedgerNormalBalance,
)
from app.models.payout import PayoutTransfer, PayoutTransferStatus
from app.models.split_execution import (
    SplitAllocation,
    SplitAllocationStatus,
    SplitExecution,
    SplitExecutionStatus,
)
from app.services.ledger_posting import post_journal_transaction
from app.services.notifications import create_notification


class PayoutAccountingError(Exception):
    """Raised when a payout accounting transition is invalid."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)



def _refresh_split_execution(db: Session, payout: PayoutTransfer) -> None:
    """Recalculate execution totals/status after a payout state transition."""
    execution = db.scalar(
        select(SplitExecution)
        .where(SplitExecution.id == payout.split_execution_id)
        .with_for_update()
    )
    if execution is None:
        raise PayoutAccountingError("Payout split execution was not found.")

    previous_status = execution.status
    allocations = db.scalars(
        select(SplitAllocation)
        .where(SplitAllocation.split_execution_id == execution.id)
        .with_for_update()
    ).all()
    allocated_minor = sum(item.allocated_minor for item in allocations)
    if allocated_minor > execution.available_minor:
        raise PayoutAccountingError(
            "Split allocations exceed the execution's available amount."
        )

    pending = any(item.status == SplitAllocationStatus.PENDING for item in allocations)
    unsuccessful = any(
        item.status in {SplitAllocationStatus.SKIPPED, SplitAllocationStatus.FAILED}
        for item in allocations
    )
    execution.allocated_minor = allocated_minor
    execution.remaining_minor = execution.available_minor - allocated_minor

    if pending:
        execution.status = SplitExecutionStatus.PENDING
        execution.completed_at = None
    else:
        if unsuccessful and allocated_minor:
            execution.status = SplitExecutionStatus.PARTIALLY_COMPLETED
        elif unsuccessful:
            execution.status = SplitExecutionStatus.FAILED
        else:
            execution.status = SplitExecutionStatus.SUCCESSFUL
        execution.completed_at = utc_now()

        # A split containing beneficiary transfers is not complete until
        # every payout is terminal. Emit its completion notification only
        # when the last pending payout has been reconciled.
        if previous_status == SplitExecutionStatus.PENDING:
            allocated_amount = allocated_minor / 100
            remaining_amount = execution.remaining_minor / 100
            status_label = execution.status.value.replace("_", " ")
            create_notification(
                db,
                user_id=execution.user_id,
                notification_type="split_execution_completed",
                title="Salary split completed",
                body=(
                    f"Your {execution.execution_type.value} salary split is "
                    f"{status_label}. "
                    f"{execution.currency_code} {allocated_amount:,.2f} allocated; "
                    f"{execution.currency_code} {remaining_amount:,.2f} remains "
                    "in your Salary Account."
                ),
                deduplication_key=f"split_execution:{execution.id}",
                data={
                    "split_execution_id": execution.id,
                    "salary_receipt_transaction_id": execution.salary_receipt_transaction_id,
                    "execution_type": execution.execution_type.value,
                    "status": execution.status.value,
                    "currency_code": execution.currency_code,
                    "original_salary_minor": execution.original_salary_minor,
                    "allocated_minor": execution.allocated_minor,
                    "remaining_minor": execution.remaining_minor,
                },
            )
    db.flush()


def _platform_account(
    db: Session,
    *,
    account_code: str,
    name: str,
    account_type: LedgerAccountType,
    normal_balance: LedgerNormalBalance,
    currency_code: str,
) -> LedgerAccount:
    account = db.scalar(
        select(LedgerAccount)
        .where(LedgerAccount.account_code == account_code)
        .with_for_update()
    )
    if account is not None:
        if (
            account.scope != LedgerAccountScope.PLATFORM
            or account.user_id is not None
            or account.account_type != account_type
            or account.normal_balance != normal_balance
            or account.currency_code != currency_code
            or account.status != LedgerAccountStatus.ACTIVE
        ):
            raise PayoutAccountingError(
                "The payout control ledger account is inconsistent or inactive."
            )
        return account

    account = LedgerAccount(
        account_code=account_code,
        name=name,
        scope=LedgerAccountScope.PLATFORM,
        account_type=account_type,
        normal_balance=normal_balance,
        currency_code=currency_code,
        user_id=None,
        status=LedgerAccountStatus.ACTIVE,
    )
    db.add(account)
    db.flush()
    return account


def _post_two_line_journal(
    db: Session,
    *,
    reference: str,
    transaction_type: JournalTransactionType,
    currency_code: str,
    description: str,
    idempotency_scope: str,
    idempotency_key: str,
    user_id: int,
    debit_account: LedgerAccount,
    credit_account: LedgerAccount,
    amount_minor: int,
    reversal_of_id: int | None = None,
) -> JournalTransaction:
    existing = db.scalar(
        select(JournalTransaction).where(
            JournalTransaction.idempotency_scope == idempotency_scope,
            JournalTransaction.idempotency_key == idempotency_key,
        ).with_for_update()
    )
    if existing is not None:
        if existing.status != JournalTransactionStatus.POSTED:
            raise PayoutAccountingError(
                "An earlier payout journal exists but is not posted."
            )
        return existing

    transaction = JournalTransaction(
        transaction_reference=reference,
        transaction_type=transaction_type,
        status=JournalTransactionStatus.PENDING,
        currency_code=currency_code,
        description=description,
        idempotency_scope=idempotency_scope,
        idempotency_key=idempotency_key,
        user_id=user_id,
        reversal_of_id=reversal_of_id,
    )
    db.add(transaction)
    db.flush()
    db.add_all([
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=debit_account.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=amount_minor,
            currency_code=currency_code,
        ),
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=credit_account.id,
            line_number=2,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount_minor,
            currency_code=currency_code,
        ),
    ])
    db.flush()
    return post_journal_transaction(db, transaction.id)


def _load_payout(db: Session, payout_transfer_id: int) -> PayoutTransfer:
    payout = db.scalar(
        select(PayoutTransfer)
        .where(PayoutTransfer.id == payout_transfer_id)
        .with_for_update()
    )
    if payout is None:
        raise PayoutAccountingError("Payout transfer was not found.")
    return payout


def _load_reservation(
    db: Session,
    payout: PayoutTransfer,
) -> tuple[JournalTransaction, LedgerAccount, LedgerAccount]:
    if payout.reservation_journal_transaction_id is None:
        raise PayoutAccountingError("Payout has no reservation journal.")

    reservation = db.scalar(
        select(JournalTransaction)
        .where(
            JournalTransaction.id == payout.reservation_journal_transaction_id
        )
        .with_for_update()
    )
    if reservation is None or reservation.status != JournalTransactionStatus.POSTED:
        raise PayoutAccountingError("Payout reservation is not posted.")

    entries = db.scalars(
        select(LedgerEntry)
        .where(LedgerEntry.journal_transaction_id == reservation.id)
        .order_by(LedgerEntry.line_number)
        .with_for_update()
    ).all()
    if len(entries) != 2:
        raise PayoutAccountingError("Payout reservation journal is malformed.")

    debit = next(
        (entry for entry in entries if entry.direction == LedgerEntryDirection.DEBIT),
        None,
    )
    credit = next(
        (entry for entry in entries if entry.direction == LedgerEntryDirection.CREDIT),
        None,
    )
    if debit is None or credit is None or debit.amount_minor != payout.amount_minor or credit.amount_minor != payout.amount_minor:
        raise PayoutAccountingError("Payout reservation amounts do not match.")

    salary = db.get(LedgerAccount, debit.ledger_account_id)
    payable = db.get(LedgerAccount, credit.ledger_account_id)
    if (
        salary is None
        or payable is None
        or salary.account_type != LedgerAccountType.CUSTOMER_SALARY
        or salary.user_id != payout.user_id
        or payable.account_type != LedgerAccountType.BENEFICIARY_PAYABLE
        or payable.scope != LedgerAccountScope.PLATFORM
        or payable.currency_code != payout.currency_code
    ):
        raise PayoutAccountingError("Payout reservation accounts are inconsistent.")
    return reservation, salary, payable


def settle_successful_payout(
    db: Session,
    *,
    payout_transfer_id: int,
    provider_transfer_code: str | None = None,
    provider_fee_minor: int = 0,
    defer_execution_refresh: bool = False,
) -> PayoutTransfer:
    """Clear Beneficiary Payable only after authoritative provider success.

    The caller owns the transaction and must commit or roll back.
    """
    payout = _load_payout(db, payout_transfer_id)
    if provider_fee_minor < 0:
        raise PayoutAccountingError("Provider fee cannot be negative.")
    if payout.provider != "hepaid" and provider_fee_minor:
        raise PayoutAccountingError("Only the HePaid adapter may report a provider fee in this integration.")
    if payout.status in {PayoutTransferStatus.FAILED, PayoutTransferStatus.REVERSED}:
        raise PayoutAccountingError("A failed or reversed payout cannot be settled.")
    if payout.journal_transaction_id is not None:
        existing = db.get(JournalTransaction, payout.journal_transaction_id)
        if existing is None or existing.status != JournalTransactionStatus.POSTED:
            raise PayoutAccountingError("Existing payout settlement is inconsistent.")
        if payout.provider_fee_minor != provider_fee_minor:
            raise PayoutAccountingError("Verified provider fee does not match the recorded payout fee.")
        payout.status = PayoutTransferStatus.SUCCESSFUL
        return payout

    _, _, payable = _load_reservation(db, payout)
    clearing_code = (
        f"hepaid-clearing:{payout.currency_code.lower()}"
        if payout.provider == "hepaid"
        else f"paystack-clearing:{payout.currency_code.lower()}"
    )
    provider_clearing = _platform_account(
        db,
        account_code=clearing_code,
        name=f"{payout.provider.title()} payout clearing ({payout.currency_code})",
        account_type=LedgerAccountType.PROVIDER_CLEARING,
        normal_balance=LedgerNormalBalance.DEBIT,
        currency_code=payout.currency_code,
    )
    digest = f"payout-settlement:{payout.id}"
    settlement = _post_two_line_journal(
        db,
        reference=f"pss_{payout.id}_{payout.transfer_reference[-24:]}",
        transaction_type=JournalTransactionType.BENEFICIARY_TRANSFER,
        currency_code=payout.currency_code,
        description="Confirmed beneficiary payout settlement",
        idempotency_scope="beneficiary_payout_settlement",
        idempotency_key=digest,
        user_id=payout.user_id,
        debit_account=payable,
        credit_account=provider_clearing,
        amount_minor=payout.amount_minor,
    )
    payout.journal_transaction_id = settlement.id
    payout.provider_transfer_code = provider_transfer_code or payout.provider_transfer_code
    payout.provider_fee_minor = provider_fee_minor
    if provider_fee_minor:
        fee_expense = _platform_account(
            db,
            account_code=f"{payout.provider}-payout-fee-expense:{payout.currency_code.lower()}",
            name=f"{payout.provider.title()} payout fee expense ({payout.currency_code})",
            account_type=LedgerAccountType.PROVIDER_FEE_EXPENSE,
            normal_balance=LedgerNormalBalance.DEBIT,
            currency_code=payout.currency_code,
        )
        fee_journal = _post_two_line_journal(
            db,
            reference=f"psfee_{payout.id}",
            transaction_type=JournalTransactionType.ADJUSTMENT,
            currency_code=payout.currency_code,
            description=f"{payout.provider.title()} beneficiary transfer fee",
            idempotency_scope="beneficiary_payout_provider_fee",
            idempotency_key=f"payout-provider-fee:{payout.id}",
            user_id=payout.user_id,
            debit_account=fee_expense,
            credit_account=provider_clearing,
            amount_minor=provider_fee_minor,
        )
        payout.provider_fee_journal_transaction_id = fee_journal.id
    payout.status = PayoutTransferStatus.SUCCESSFUL
    payout.confirmed_at = utc_now()
    payout.failure_code = None
    payout.failure_message = None

    allocation = db.scalar(
        select(SplitAllocation)
        .where(SplitAllocation.id == payout.split_allocation_id)
        .with_for_update()
    )
    if allocation is None:
        raise PayoutAccountingError("Payout split allocation was not found.")
    allocation.status = SplitAllocationStatus.ALLOCATED
    allocation.allocated_minor = payout.amount_minor
    allocation.skip_reason = None
    allocation.journal_transaction_id = settlement.id
    if not defer_execution_refresh:
        _refresh_split_execution(db, payout)
    create_notification(
        db,
        user_id=payout.user_id,
        notification_type="beneficiary_payout_successful",
        title="Beneficiary transfer successful",
        body=(
            f"Your transfer of {payout.currency_code} "
            f"{payout.amount_minor / 100:,.2f} to "
            f"{payout.beneficiary_name_snapshot} was confirmed successful."
        ),
        deduplication_key=f"beneficiary_payout_successful:{payout.id}",
        data={
            "payout_transfer_id": payout.id,
            "transaction_reference": payout.transfer_reference,
            "currency_code": payout.currency_code,
            "amount_minor": payout.amount_minor,
            "beneficiary_name": payout.beneficiary_name_snapshot,
            "bank_name": payout.bank_name_snapshot,
            "account_number_last4": payout.account_number_last4_snapshot,
            "provider_fee_minor": payout.provider_fee_minor,
            "provider_reference": payout.provider_transfer_code,
            "status": payout.status.value,
            "confirmed_at": payout.confirmed_at.isoformat() if payout.confirmed_at else None,
        },
    )
    db.flush()
    return payout


def fail_reserved_payout(
    db: Session,
    *,
    payout_transfer_id: int,
    failure_code: str,
    failure_message: str,
) -> PayoutTransfer:
    """Reverse the reservation after a definitive provider failure."""
    payout = _load_payout(db, payout_transfer_id)
    if payout.status == PayoutTransferStatus.SUCCESSFUL:
        raise PayoutAccountingError("A successful payout cannot be failed.")
    if payout.status == PayoutTransferStatus.REVERSED:
        raise PayoutAccountingError("A reversed payout cannot be failed.")
    if payout.status == PayoutTransferStatus.FAILED:
        return payout
    if payout.journal_transaction_id is not None:
        raise PayoutAccountingError("A settled payout must use reversal processing.")

    reservation, salary, payable = _load_reservation(db, payout)
    reversal = _post_two_line_journal(
        db,
        reference=f"psf_{payout.id}_{reservation.id}",
        transaction_type=JournalTransactionType.REVERSAL,
        currency_code=payout.currency_code,
        description="Restore salary funds after definitive beneficiary payout failure",
        idempotency_scope="beneficiary_payout_failure_reversal",
        idempotency_key=f"payout-failure-reversal:{payout.id}",
        user_id=payout.user_id,
        debit_account=payable,
        credit_account=salary,
        amount_minor=payout.amount_minor,
        reversal_of_id=reservation.id,
    )
    payout.status = PayoutTransferStatus.FAILED
    payout.failure_code = failure_code[:100]
    payout.failure_message = failure_message[:500]
    allocation = db.scalar(
        select(SplitAllocation)
        .where(SplitAllocation.id == payout.split_allocation_id)
        .with_for_update()
    )
    if allocation is None:
        raise PayoutAccountingError("Payout split allocation was not found.")
    allocation.status = SplitAllocationStatus.FAILED
    allocation.allocated_minor = 0
    allocation.skip_reason = "beneficiary_transfer_failed"
    allocation.journal_transaction_id = reversal.id
    _refresh_split_execution(db, payout)
    create_notification(
        db,
        user_id=payout.user_id,
        notification_type="beneficiary_payout_failed",
        title="Beneficiary transfer failed",
        body=(
            f"A beneficiary transfer of {payout.currency_code} "
            f"{payout.amount_minor / 100:,.2f} to "
            f"{payout.beneficiary_name_snapshot} could not be completed. "
            "The reserved amount has been restored to your Salary Account."
        ),
        deduplication_key=f"beneficiary_payout_failed:{payout.id}",
        data={
            "payout_transfer_id": payout.id,
            "transaction_reference": payout.transfer_reference,
            "currency_code": payout.currency_code,
            "amount_minor": payout.amount_minor,
            "status": payout.status.value,
        },
    )
    db.flush()
    return payout


def reverse_successful_payout(
    db: Session,
    *,
    payout_transfer_id: int,
    provider_reversal_reference: str,
) -> PayoutTransfer:
    """Record a provider reversal and restore the customer's salary allocation."""
    payout = _load_payout(db, payout_transfer_id)
    reversal_reference = provider_reversal_reference.strip()
    if not reversal_reference or len(reversal_reference) > 150:
        raise PayoutAccountingError("A valid provider reversal reference is required.")
    if payout.status == PayoutTransferStatus.REVERSED:
        if payout.provider_reversal_reference != reversal_reference:
            raise PayoutAccountingError("Payout was already reversed with a different provider reference.")
        return payout
    if payout.status != PayoutTransferStatus.SUCCESSFUL or payout.journal_transaction_id is None:
        raise PayoutAccountingError("Only a settled payout can be reversed.")

    settlement = db.scalar(
        select(JournalTransaction)
        .where(JournalTransaction.id == payout.journal_transaction_id)
        .with_for_update()
    )
    if settlement is None or settlement.status != JournalTransactionStatus.POSTED:
        raise PayoutAccountingError("Payout settlement journal is not posted.")
    settlement_entries = db.scalars(
        select(LedgerEntry)
        .where(LedgerEntry.journal_transaction_id == settlement.id)
        .order_by(LedgerEntry.line_number)
        .with_for_update()
    ).all()
    if len(settlement_entries) != 2:
        raise PayoutAccountingError("Payout settlement journal is malformed.")
    debit = next((e for e in settlement_entries if e.direction == LedgerEntryDirection.DEBIT), None)
    credit = next((e for e in settlement_entries if e.direction == LedgerEntryDirection.CREDIT), None)
    if debit is None or credit is None or debit.amount_minor != payout.amount_minor or credit.amount_minor != payout.amount_minor:
        raise PayoutAccountingError("Payout settlement amounts do not match.")
    payable = db.get(LedgerAccount, debit.ledger_account_id)
    provider_clearing = db.get(LedgerAccount, credit.ledger_account_id)
    if payable is None or provider_clearing is None or payable.account_type != LedgerAccountType.BENEFICIARY_PAYABLE or provider_clearing.account_type != LedgerAccountType.PROVIDER_CLEARING:
        raise PayoutAccountingError("Payout settlement accounts are inconsistent.")

    reservation, salary, _ = _load_reservation(db, payout)
    _post_two_line_journal(
        db,
        reference=f"pspr_{payout.id}_{settlement.id}",
        transaction_type=JournalTransactionType.REVERSAL,
        currency_code=payout.currency_code,
        description="Reverse provider-cleared beneficiary payout",
        idempotency_scope="beneficiary_payout_provider_reversal",
        idempotency_key=f"payout-provider-reversal:{payout.id}",
        user_id=payout.user_id,
        debit_account=provider_clearing,
        credit_account=payable,
        amount_minor=payout.amount_minor,
        reversal_of_id=settlement.id,
    )
    _post_two_line_journal(
        db,
        reference=f"psrr_{payout.id}_{reservation.id}",
        transaction_type=JournalTransactionType.REVERSAL,
        currency_code=payout.currency_code,
        description="Restore salary funds after provider payout reversal",
        idempotency_scope="beneficiary_payout_reversal_release",
        idempotency_key=f"payout-reversal-release:{payout.id}",
        user_id=payout.user_id,
        debit_account=payable,
        credit_account=salary,
        amount_minor=payout.amount_minor,
        reversal_of_id=reservation.id,
    )
    payout.status = PayoutTransferStatus.REVERSED
    payout.provider_reversal_reference = reversal_reference
    payout.failure_code = "provider_transfer_reversed"
    payout.failure_message = "The provider reversed the beneficiary transfer."
    allocation = db.scalar(
        select(SplitAllocation)
        .where(SplitAllocation.id == payout.split_allocation_id)
        .with_for_update()
    )
    if allocation is None:
        raise PayoutAccountingError("Payout split allocation was not found.")
    allocation.status = SplitAllocationStatus.FAILED
    allocation.allocated_minor = 0
    allocation.skip_reason = "beneficiary_transfer_reversed"
    _refresh_split_execution(db, payout)
    create_notification(
        db,
        user_id=payout.user_id,
        notification_type="beneficiary_payout_reversed",
        title="Beneficiary transfer reversed",
        body=(
            f"A previously successful transfer of {payout.currency_code} "
            f"{payout.amount_minor / 100:,.2f} was reversed. "
            "The corresponding salary allocation has been restored."
        ),
        deduplication_key=f"beneficiary_payout_reversed:{payout.id}",
        data={
            "payout_transfer_id": payout.id,
            "transaction_reference": payout.transfer_reference,
            "currency_code": payout.currency_code,
            "amount_minor": payout.amount_minor,
            "status": payout.status.value,
        },
    )
    db.flush()
    return payout
