import hashlib
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.destinations import Beneficiary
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
from app.models.payout import (
    OutboxEvent,
    OutboxEventStatus,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.models.split_execution import (
    SplitAllocation,
    SplitAllocationStatus,
    SplitExecution,
)
from app.services.ledger_balances import get_ledger_account_balance
from app.services.ledger_posting import post_journal_transaction
from app.services.payout_accounting import _refresh_split_execution


class PayoutReservationError(Exception):
    """Raised when a beneficiary payout cannot be reserved safely."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _beneficiary_payable_account(
    db: Session,
    *,
    currency_code: str,
) -> LedgerAccount:
    account_code = f"beneficiary-payable:{currency_code.lower()}"
    account = db.scalar(
        select(LedgerAccount)
        .where(LedgerAccount.account_code == account_code)
        .with_for_update()
    )
    if account is not None:
        if (
            account.scope != LedgerAccountScope.PLATFORM
            or account.user_id is not None
            or account.account_type != LedgerAccountType.BENEFICIARY_PAYABLE
            or account.normal_balance != LedgerNormalBalance.CREDIT
            or account.currency_code != currency_code
            or account.status != LedgerAccountStatus.ACTIVE
        ):
            raise PayoutReservationError(
                "The Beneficiary Payable ledger account is inconsistent or inactive."
            )
        return account

    account = LedgerAccount(
        account_code=account_code,
        name=f"Beneficiary payouts payable ({currency_code})",
        scope=LedgerAccountScope.PLATFORM,
        account_type=LedgerAccountType.BENEFICIARY_PAYABLE,
        normal_balance=LedgerNormalBalance.CREDIT,
        currency_code=currency_code,
        user_id=None,
        status=LedgerAccountStatus.ACTIVE,
    )
    db.add(account)
    db.flush()
    return account


def reserve_beneficiary_payout(
    db: Session,
    *,
    execution: SplitExecution,
    allocation: SplitAllocation,
    beneficiary: Beneficiary,
    salary_ledger: LedgerAccount,
) -> PayoutTransfer:
    """
    Reserve a beneficiary allocation without contacting the payout provider.

    The caller owns the database transaction. This function creates the
    balanced salary-to-payable journal, payout instruction, and outbox
    message atomically. It never treats a reservation as a completed
    external transfer.
    """
    if allocation.split_execution_id != execution.id:
        raise PayoutReservationError("Allocation does not belong to this execution.")
    if allocation.destination_type != "beneficiary":
        raise PayoutReservationError("Only beneficiary allocations can be reserved.")
    if allocation.destination_id_snapshot != beneficiary.id:
        raise PayoutReservationError("Allocation does not match the beneficiary.")
    if execution.user_id != beneficiary.user_id:
        raise PayoutReservationError("Beneficiary does not belong to the execution owner.")
    if (
        beneficiary.archived_at is not None
        or beneficiary.account_validation_status != "verified"
        or beneficiary.account_verified_at is None
        or beneficiary.payout_provider not in {"paystack", "hepaid"}
        or not beneficiary.bank_code
        or not beneficiary.account_name
    ):
        raise PayoutReservationError(
            "Beneficiary must have a verified bank account before reservation."
        )
    if beneficiary.payout_provider == "paystack" and (
        beneficiary.provider_recipient_status != "provisioned"
        or not beneficiary.provider_recipient_code
    ):
        raise PayoutReservationError(
            "Paystack beneficiaries must have a provisioned recipient before reservation."
        )
    if beneficiary.payout_provider == "hepaid" and (
        beneficiary.provider_recipient_status != "not_required"
        or beneficiary.provider_recipient_code is not None
    ):
        raise PayoutReservationError(
            "HePaid beneficiaries must not have a provider recipient record."
        )
    if (
        salary_ledger.scope != LedgerAccountScope.USER
        or salary_ledger.user_id != execution.user_id
        or salary_ledger.account_type != LedgerAccountType.CUSTOMER_SALARY
        or salary_ledger.salary_account_id != execution.salary_account_id
        or salary_ledger.currency_code != execution.currency_code
        or salary_ledger.status != LedgerAccountStatus.ACTIVE
    ):
        raise PayoutReservationError("Salary ledger does not match this execution.")
    amount_minor = int(allocation.requested_minor)
    if amount_minor <= 0:
        raise PayoutReservationError("Payout amount must be positive.")

    existing = db.scalar(
        select(PayoutTransfer)
        .where(PayoutTransfer.split_allocation_id == allocation.id)
        .with_for_update()
    )
    if existing is not None:
        if (
            existing.user_id != execution.user_id
            or existing.amount_minor != amount_minor
            or existing.currency_code != execution.currency_code
        ):
            raise PayoutReservationError(
                "An existing payout instruction conflicts with this allocation."
            )
        return existing

    # Lock the source ledger account before checking its posted balance.
    # The salary-account row is also locked by the split execution path;
    # this additional lock protects callers that use this service directly.
    locked_salary_ledger = db.scalar(
        select(LedgerAccount)
        .where(
            LedgerAccount.id == salary_ledger.id,
            LedgerAccount.user_id == execution.user_id,
        )
        .with_for_update()
    )
    if locked_salary_ledger is None:
        raise PayoutReservationError("Salary ledger account is unavailable.")

    # Re-check after taking the source-account lock. This closes the race
    # where two concurrent requests both pass the first existence check.
    existing = db.scalar(
        select(PayoutTransfer)
        .where(PayoutTransfer.split_allocation_id == allocation.id)
        .with_for_update()
    )
    if existing is not None:
        if (
            existing.user_id != execution.user_id
            or existing.amount_minor != amount_minor
            or existing.currency_code != execution.currency_code
        ):
            raise PayoutReservationError(
                "An existing payout instruction conflicts with this allocation."
            )
        return existing

    balance = get_ledger_account_balance(
        db,
        locked_salary_ledger.id,
        user_id=execution.user_id,
    )
    if balance.balance_minor < amount_minor:
        raise PayoutReservationError(
            "Insufficient posted Salary Account funds for this payout reservation."
        )

    digest = hashlib.sha256(
        f"paysplit-beneficiary-payout:{allocation.id}".encode("utf-8")
    ).hexdigest()
    reservation_reference = f"bpr_{digest[:40]}"
    transfer_reference = f"psp_{digest[:40]}"
    idempotency_key = f"beneficiary-allocation:{allocation.id}"

    payable_ledger = _beneficiary_payable_account(
        db,
        currency_code=execution.currency_code,
    )

    reservation = JournalTransaction(
        transaction_reference=reservation_reference,
        transaction_type=JournalTransactionType.ADJUSTMENT,
        status=JournalTransactionStatus.PENDING,
        currency_code=execution.currency_code,
        description=(
            f"Funds reserved for beneficiary payout: "
            f"{allocation.destination_name_snapshot}"
        ),
        idempotency_scope="beneficiary_payout_reservation",
        idempotency_key=digest[:64],
        user_id=execution.user_id,
    )
    db.add(reservation)
    db.flush()

    db.add_all([
        LedgerEntry(
            journal_transaction_id=reservation.id,
            ledger_account_id=locked_salary_ledger.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=amount_minor,
            currency_code=execution.currency_code,
        ),
        LedgerEntry(
            journal_transaction_id=reservation.id,
            ledger_account_id=payable_ledger.id,
            line_number=2,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount_minor,
            currency_code=execution.currency_code,
        ),
    ])
    db.flush()
    post_journal_transaction(db, reservation.id)

    payout = PayoutTransfer(
        user_id=execution.user_id,
        split_execution_id=execution.id,
        split_allocation_id=allocation.id,
        beneficiary_id=beneficiary.id,
        salary_receipt_transaction_id=execution.salary_receipt_transaction_id,
        reservation_journal_transaction_id=reservation.id,
        provider=beneficiary.payout_provider,
        transfer_reference=transfer_reference,
        provider_recipient_code=beneficiary.provider_recipient_code,
        idempotency_key=idempotency_key,
        amount_minor=amount_minor,
        currency_code=execution.currency_code,
        beneficiary_name_snapshot=beneficiary.name,
        account_name_snapshot=beneficiary.account_name,
        bank_name_snapshot=beneficiary.bank_name,
        bank_code_snapshot=beneficiary.bank_code,
        account_number_last4_snapshot=beneficiary.account_number_last4,
        narration_snapshot=beneficiary.narration,
        status=PayoutTransferStatus.CREATED,
    )
    db.add(payout)
    db.flush()

    db.add(OutboxEvent(
        event_type="payout.dispatch_requested",
        aggregate_type="payout_transfer",
        aggregate_id=str(payout.id),
        deduplication_key=f"payout:dispatch:{payout.id}",
        payload={"payout_transfer_id": payout.id},
        status=OutboxEventStatus.PENDING,
    ))

    allocation.status = SplitAllocationStatus.PENDING
    allocation.allocated_minor = amount_minor
    allocation.skip_reason = None
    allocation.journal_transaction_id = reservation.id
    _refresh_split_execution(db, payout)
    db.flush()

    return payout
