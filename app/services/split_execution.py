import hashlib
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN

from fastapi import HTTPException, status
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.models import user
from app.models.destinations import Wallet, Beneficiary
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
from app.models.payment_event import IncomingPaymentEvent
from app.models.salary_account import (
    SalaryAccount,
    SalaryAccountStatus,
)
from app.models.split_execution import (
    SplitExecution,
    SplitExecutionType,
    SplitExecutionStatus,
    SplitAllocation,
    SplitAllocationStatus,
)
from app.models.split_rule import (
    AllocationType,
    SplitRule,
    SplitRuleStatus,
)
from app.services.eligibility import (
    FinancialOperation,
    enforce_eligibility,
)
from app.services.ledger_balances import get_ledger_account_balance
from app.services.ledger_posting import post_journal_transaction
from app.services.notifications import create_notification
from app.models.user import User
from app.core.config import settings
from app.services.payout_worker import payout_dispatch_enabled
from app.services.payout_reservations import reserve_beneficiary_payout

def utc_now():
    return datetime.now(timezone.utc)


def _minor_units(value: Decimal) -> int:
    return int(
        (value * Decimal("100")).quantize(
            Decimal("1"),
            rounding=ROUND_DOWN,
        )
    )


def _percentage_minor(
    original_salary_minor: int,
    percentage: Decimal,
) -> int:
    return int(
        (
            Decimal(original_salary_minor)
            * percentage
            / Decimal("100")
        ).quantize(
            Decimal("1"),
            rounding=ROUND_DOWN,
        )
    )


def _get_receipt_context(
    db: Session,
    receipt_id: int,
    user_id: int,
    *,
    lock_salary_account: bool = True,
):
    receipt = db.scalar(
        select(JournalTransaction).where(
            JournalTransaction.id == receipt_id,
            JournalTransaction.user_id == user_id,
            JournalTransaction.transaction_type
            == JournalTransactionType.SALARY_RECEIPT,
            JournalTransaction.status
            == JournalTransactionStatus.POSTED,
        )
    )

    if receipt is None:
        raise HTTPException(
            status_code=404,
            detail="Salary receipt not found.",
        )
        # Derive the salary account directly from the posted receipt's
    # customer salary ledger entry. Do not depend on the webhook event.
    salary_account_id = db.scalar(
        select(LedgerAccount.salary_account_id)
        .join(
            LedgerEntry,
            LedgerEntry.ledger_account_id == LedgerAccount.id,
        )
        .where(
            LedgerEntry.journal_transaction_id == receipt.id,
            LedgerEntry.direction == LedgerEntryDirection.CREDIT,
            LedgerAccount.user_id == user_id,
            LedgerAccount.account_type
            == LedgerAccountType.CUSTOMER_SALARY,
            LedgerAccount.salary_account_id.is_not(None),
        )
        .limit(1)
    )

    if salary_account_id is None:
        raise HTTPException(
            status_code=409,
            detail="Salary receipt has no associated customer salary ledger account.",
        )

    salary_query = select(SalaryAccount).where(
        SalaryAccount.id == salary_account_id,
        SalaryAccount.user_id == user_id,
        SalaryAccount.status == SalaryAccountStatus.ACTIVE,
    )

    if lock_salary_account:
        salary_query = salary_query.with_for_update()

    salary_account = db.scalar(salary_query)

    if salary_account is None:
        raise HTTPException(
            status_code=409,
            detail="The linked salary account is unavailable.",
        )

    if lock_salary_account:
        salary_query = salary_query.with_for_update()

    salary_account = db.scalar(salary_query)

    if salary_account is None:
        raise HTTPException(
            status_code=409,
            detail="The linked salary account is unavailable.",
        )

    salary_ledger = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.salary_account_id == salary_account.id,
            LedgerAccount.user_id == user_id,
            LedgerAccount.account_type
            == LedgerAccountType.CUSTOMER_SALARY,
            LedgerAccount.status == LedgerAccountStatus.ACTIVE,
        )
    )

    if salary_ledger is None:
        raise HTTPException(
            status_code=409,
            detail="Salary ledger account is unavailable.",
        )

    receipt_credit = db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0))
        .where(
            LedgerEntry.journal_transaction_id == receipt.id,
            LedgerEntry.ledger_account_id == salary_ledger.id,
            LedgerEntry.direction == LedgerEntryDirection.CREDIT,
        )
    )

    original_salary_minor = int(receipt_credit or 0)

    if original_salary_minor <= 0:
        raise HTTPException(
            status_code=409,
            detail="The salary receipt has no valid credited amount.",
        )

    balance = get_ledger_account_balance(
        db,
        salary_ledger.id,
        user_id=user_id,
    )

    if balance.balance_minor < 0:
        raise HTTPException(
            status_code=409,
            detail="Salary ledger has an invalid negative balance.",
        )

    return (
        receipt,
        salary_account,
        salary_ledger,
        original_salary_minor,
        balance.balance_minor,
    )


def _get_active_rules(db: Session, user_id: int):
    return db.scalars(
        select(SplitRule)
        .where(
            SplitRule.user_id == user_id,
            SplitRule.status == SplitRuleStatus.ACTIVE,
            SplitRule.archived_at.is_(None),
        )
        .order_by(
            SplitRule.priority.asc(),
            SplitRule.created_at.asc(),
            SplitRule.id.asc(),
        )
    ).all()


def _destination_snapshot(
    db: Session,
    rule: SplitRule,
    user_id: int,
):
    if rule.wallet_id is not None:
        wallet = db.scalar(
            select(Wallet).where(
                Wallet.id == rule.wallet_id,
                Wallet.user_id == user_id,
                Wallet.archived_at.is_(None),
            )
        )

        if wallet is None:
            return None

        return {
            "type": "wallet",
            "id": wallet.id,
            "name": wallet.name,
            "category": getattr(
                wallet.category, "value", str(wallet.category)
            ),
            "record": wallet,
        }

    if rule.beneficiary_id is not None:
        beneficiary = db.scalar(
            select(Beneficiary).where(
                Beneficiary.id == rule.beneficiary_id,
                Beneficiary.user_id == user_id,
                Beneficiary.archived_at.is_(None),
            )
        )

        if beneficiary is None:
            return None

        return {
            "type": "beneficiary",
            "id": beneficiary.id,
            "name": beneficiary.name,
            "category": getattr(
                beneficiary.category,
                "value",
                str(beneficiary.category),
            ),
            "record": beneficiary,
        }

    return None


def _wallet_ledger_account(
    db: Session,
    wallet: Wallet,
    user_id: int,
):
    account = db.scalar(
        select(LedgerAccount)
        .where(
            LedgerAccount.wallet_id == wallet.id,
            LedgerAccount.user_id == user_id,
        )
        .with_for_update()
    )

    if account is not None:
        if (
            account.currency_code != wallet.currency_code
            or account.status != LedgerAccountStatus.ACTIVE
        ):
            raise HTTPException(
                status_code=409,
                detail="Wallet ledger account is inconsistent or inactive.",
            )
        return account

    account = LedgerAccount(
        account_code=f"wallet:{wallet.id}",
        name=f"Wallet balance: {wallet.name}",
        scope=LedgerAccountScope.USER,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        normal_balance=LedgerNormalBalance.CREDIT,
        currency_code=wallet.currency_code,
        user_id=user_id,
        wallet_id=wallet.id,
        status=LedgerAccountStatus.ACTIVE,
    )
    db.add(account)
    db.flush()
    return account


def _post_wallet_allocation(
    db: Session,
    *,
    execution: SplitExecution,
    rule: SplitRule,
    salary_ledger: LedgerAccount,
    wallet: Wallet,
    amount_minor: int,
):
    wallet_ledger = _wallet_ledger_account(
        db,
        wallet,
        execution.user_id,
    )

    digest = hashlib.sha256(
        f"split:{execution.id}:{rule.id}".encode()
    ).hexdigest()

    transaction = JournalTransaction(
        transaction_reference=f"wal_{digest[:40]}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=JournalTransactionStatus.PENDING,
        currency_code=execution.currency_code,
        description=f"Salary allocation to Wallet: {wallet.name}",
        idempotency_scope="wallet_split_allocation",
        idempotency_key=digest[:64],
        user_id=execution.user_id,
    )
    db.add(transaction)
    db.flush()

    db.add_all([
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=salary_ledger.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=amount_minor,
            currency_code=execution.currency_code,
        ),
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=wallet_ledger.id,
            line_number=2,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount_minor,
            currency_code=execution.currency_code,
        ),
    ])
    db.flush()

    post_journal_transaction(db, transaction.id)
    return transaction


def _execution_status(
    allocated_minor: int,
    skipped_count: int,
) -> SplitExecutionStatus:
    if allocated_minor <= 0 and skipped_count:
        return SplitExecutionStatus.FAILED

    if skipped_count:
        return SplitExecutionStatus.PARTIALLY_COMPLETED

    return SplitExecutionStatus.SUCCESSFUL


def execute_split_for_salary_receipt(
    db: Session,
    *,
    receipt_id: int,
    user_id: int,
    execution_type: SplitExecutionType,
    idempotency_key: str | None = None,
) -> SplitExecution:
    """
    Execute active split rules against one posted salary receipt.

    The caller owns the database transaction. This function flushes
    but does not commit, allowing salary receipt + automatic allocations
    to be committed atomically.
    """

    if execution_type == SplitExecutionType.AUTOMATIC:
        idempotency_key = f"automatic:receipt:{receipt_id}"

    if not idempotency_key or not 16 <= len(idempotency_key) <= 128:
        raise HTTPException(
            status_code=422,
            detail="A valid idempotency key is required.",
        )

    existing = db.scalar(
        select(SplitExecution).where(
            SplitExecution.salary_receipt_transaction_id == receipt_id,
            SplitExecution.execution_type == execution_type,
        )
    )

    if existing is not None:
        if existing.idempotency_key == idempotency_key:
            return existing

        raise HTTPException(
            status_code=409,
            detail="This execution type has already been performed for this salary receipt.",
        )

    user = db.get(User, user_id)

    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")

    enforce_eligibility(
        db,
        user,
        FinancialOperation.EXECUTE_SPLIT,
    )

    (
        receipt,
        salary_account,
        salary_ledger,
        original_salary_minor,
        current_balance_minor,
    ) = _get_receipt_context(
        db,
        receipt_id,
        user_id,
        lock_salary_account=True,
    )
    existing = db.scalar(
        select(SplitExecution).where(
            SplitExecution.salary_receipt_transaction_id == receipt_id,
            SplitExecution.execution_type == execution_type,
        )
    )

    if existing is not None:
        if existing.idempotency_key == idempotency_key:
            return existing

        raise HTTPException(
            status_code=409,
            detail="This execution type has already been performed for this salary receipt.",
        )

    existing_key = db.scalar(
        select(SplitExecution).where(
            SplitExecution.user_id == user_id,
            SplitExecution.idempotency_key == idempotency_key,
        )
    )

    if existing_key is not None:
        raise HTTPException(
            status_code=409,
            detail="This idempotency key has already been used.",
        )

    if receipt.currency_code != salary_account.currency_code:
        raise HTTPException(
            status_code=409,
            detail="Salary receipt currency does not match the salary account.",
        )

    previous_executions = db.scalars(
        select(SplitExecution).where(
            SplitExecution.salary_receipt_transaction_id == receipt_id
        )
    ).all()

    previously_allocated = sum(
        item.allocated_minor for item in previous_executions
    )

    receipt_unallocated = max(
        0,
        original_salary_minor - previously_allocated,
    )

    available_minor = min(
        receipt_unallocated,
        current_balance_minor,
    )

    execution = SplitExecution(
        user_id=user_id,
        salary_account_id=salary_account.id,
        salary_receipt_transaction_id=receipt.id,
        execution_type=execution_type,
        status=SplitExecutionStatus.PENDING,
        idempotency_key=idempotency_key,
        currency_code=receipt.currency_code,
        original_salary_minor=original_salary_minor,
        available_minor=available_minor,
        allocated_minor=0,
        remaining_minor=available_minor,
        initiated_at=utc_now(),
    )
    db.add(execution)
    db.flush()

    rules = _get_active_rules(db, user_id)

    already_allocated_rule_ids = set()
    if previous_executions:
        # A rule is considered processed once an allocation outcome has
        # been recorded, not only when funds were successfully allocated.
        # This prevents manual Run Now from retrying rules that were already
        # skipped automatically (for example, insufficient funds or an
        # unavailable destination) and preserves the one-outcome-per-rule
        # history for a salary receipt.
        prior_allocations = db.scalars(
            select(SplitAllocation).where(
                SplitAllocation.split_execution_id.in_(
                    [item.id for item in previous_executions]
                )
            )
        ).all()

        already_allocated_rule_ids = {
            item.split_rule_id
            for item in prior_allocations
            if item.split_rule_id is not None
        }

    remaining_minor = available_minor
    allocated_total = 0
    skipped_count = 0
    pending_payout_count = 0

    for rule in rules:
        if rule.id in already_allocated_rule_ids:
            continue

        destination = _destination_snapshot(
            db,
            rule,
            user_id,
        )

        allocation_type = getattr(
            rule.allocation_type,
            "value",
            str(rule.allocation_type),
        )

        if allocation_type == AllocationType.PERCENTAGE.value:
            requested_minor = _percentage_minor(
                original_salary_minor,
                Decimal(rule.allocation_value),
            )
        else:
            requested_minor = _minor_units(
                Decimal(rule.allocation_value)
            )

        destination_type = (
            destination["type"] if destination else
            "wallet" if rule.wallet_id is not None else "beneficiary"
        )
        destination_id = (
            destination["id"] if destination else
            rule.wallet_id or rule.beneficiary_id
        )
        destination_name = (
            destination["name"] if destination else rule.name
        )
        destination_category = (
            destination["category"] if destination else None
        )

        skip_reason = None
        allocation_status = SplitAllocationStatus.SKIPPED
        allocated_minor = 0
        journal_id = None
        reserve_payout = False

        if destination is None:
            skip_reason = "destination_unavailable"

        elif destination_type == "beneficiary":
            beneficiary = destination["record"]
            if not payout_dispatch_enabled(settings):
                skip_reason = "payout_dispatch_disabled"
            elif (
                beneficiary.payout_provider != "hepaid"
                or beneficiary.account_validation_status != "verified"
                or beneficiary.account_verified_at is None
                or beneficiary.provider_recipient_status != "not_required"
                or beneficiary.provider_recipient_code is not None
            ):
                # Existing Paystack beneficiaries must be re-verified with
                # HePaid before they can receive new payout reservations.
                skip_reason = "beneficiary_requires_hepaid_reverification"
            elif receipt.currency_code != "NGN":
                # The supplied HePaid collection and payout contracts support NGN today.
                skip_reason = "currency_mismatch"
            elif requested_minor <= 0:
                skip_reason = "rounded_allocation_is_zero"
            elif requested_minor > remaining_minor:
                skip_reason = "insufficient_available_funds"
            else:
                allocation_status = SplitAllocationStatus.PENDING
                allocated_minor = requested_minor
                remaining_minor -= allocated_minor
                allocated_total += allocated_minor
                pending_payout_count += 1
                reserve_payout = True

        elif destination["record"].currency_code != receipt.currency_code:
            skip_reason = "currency_mismatch"

        elif requested_minor <= 0:
            skip_reason = "rounded_allocation_is_zero"

        elif requested_minor > remaining_minor:
            skip_reason = "insufficient_available_funds"

        else:
            transaction = _post_wallet_allocation(
                db,
                execution=execution,
                rule=rule,
                salary_ledger=salary_ledger,
                wallet=destination["record"],
                amount_minor=requested_minor,
            )
            journal_id = transaction.id
            allocated_minor = requested_minor
            allocation_status = SplitAllocationStatus.ALLOCATED
            remaining_minor -= allocated_minor
            allocated_total += allocated_minor

        if allocation_status == SplitAllocationStatus.SKIPPED:
            skipped_count += 1

        allocation = SplitAllocation(
            split_execution_id=execution.id,
            split_rule_id=rule.id,
            rule_name_snapshot=rule.name,
            allocation_type_snapshot=allocation_type,
            allocation_value_snapshot=Decimal(rule.allocation_value),
            priority_snapshot=rule.priority,
            destination_type=destination_type,
            destination_id_snapshot=destination_id,
            destination_name_snapshot=destination_name,
            destination_category_snapshot=destination_category,
            requested_minor=requested_minor,
            available_minor=remaining_minor + allocated_minor,
            allocated_minor=allocated_minor,
            status=allocation_status,
            skip_reason=skip_reason,
            journal_transaction_id=journal_id,
        )
        db.add(allocation)
        if reserve_payout:
            # The payout instruction, reservation journal and dispatch outbox
            # are created in this same transaction as the split execution.
            # No provider request occurs here; the worker handles dispatch.
            db.flush()
            reserve_beneficiary_payout(
                db,
                execution=execution,
                allocation=allocation,
                beneficiary=beneficiary,
                salary_ledger=salary_ledger,
            )

    execution.allocated_minor = allocated_total
    execution.remaining_minor = remaining_minor
    execution.status = (
        SplitExecutionStatus.PENDING
        if pending_payout_count
        else _execution_status(allocated_total, skipped_count)
    )
    execution.completed_at = None if pending_payout_count else utc_now()
    db.flush()

    # Do not send a completion notification while any external payout is
    # pending. The payout accounting transition sends it when the final
    # beneficiary transfer reaches a terminal state.
    if not pending_payout_count:
        allocated_amount = Decimal(execution.allocated_minor) / Decimal(100)
        remaining_amount = Decimal(execution.remaining_minor) / Decimal(100)
        status_label = execution.status.value.replace("_", " ").title()
        create_notification(
            db,
            user_id=user_id,
            notification_type="split_execution_completed",
            title="Salary split completed",
            body=(
                f"Your {execution.execution_type.value} salary split is "
                f"{status_label.lower()}. "
                f"{execution.currency_code} {allocated_amount:,.2f} allocated; "
                f"{execution.currency_code} {remaining_amount:,.2f} remains "
                "in your Salary Account."
            ),
            deduplication_key=f"split_execution:{execution.id}",
            data={
                "split_execution_id": execution.id,
                "salary_receipt_transaction_id": receipt.id,
                "execution_type": execution.execution_type.value,
                "status": execution.status.value,
                "currency_code": execution.currency_code,
                "original_salary_minor": execution.original_salary_minor,
                "allocated_minor": execution.allocated_minor,
                "remaining_minor": execution.remaining_minor,
            },
        )

    return execution

def execution_response_data(db: Session, execution: SplitExecution) -> dict:
    allocations = db.scalars(
        select(SplitAllocation)
        .where(SplitAllocation.split_execution_id == execution.id)
        .order_by(SplitAllocation.id.asc())
    ).all()

    return {
        "id": execution.id,
        "salary_receipt_transaction_id": (
            execution.salary_receipt_transaction_id
        ),
        "execution_type": execution.execution_type.value,
        "status": execution.status.value,
        "currency_code": execution.currency_code,
        "original_salary_minor": execution.original_salary_minor,
        "available_minor": execution.available_minor,
        "allocated_minor": execution.allocated_minor,
        "remaining_minor": execution.remaining_minor,
        "initiated_at": execution.initiated_at,
        "completed_at": execution.completed_at,
        "allocations": [
            {
                "id": item.id,
                "split_rule_id": item.split_rule_id,
                "rule_name": item.rule_name_snapshot,
                "allocation_type": item.allocation_type_snapshot,
                "allocation_value": item.allocation_value_snapshot,
                "priority": item.priority_snapshot,
                "destination_type": item.destination_type,
                "destination_id": item.destination_id_snapshot,
                "destination_name": item.destination_name_snapshot,
                "destination_category": (
                    item.destination_category_snapshot
                ),
                "requested_minor": item.requested_minor,
                "available_minor": item.available_minor,
                "allocated_minor": item.allocated_minor,
                "status": item.status.value,
                "skip_reason": item.skip_reason,
                "journal_transaction_id": item.journal_transaction_id,
                "created_at": item.created_at,
            }
            for item in allocations
        ],
    }


def preview_split_for_salary_receipt(
    db: Session,
    *,
    receipt_id: int,
    user_id: int,
) -> dict:
    (
        receipt,
        salary_account,
        salary_ledger,
        original_salary_minor,
        current_balance_minor,
    ) = _get_receipt_context(
        db,
        receipt_id,
        user_id,
        lock_salary_account=False,
    )

    previous = db.scalars(
        select(SplitExecution).where(
            SplitExecution.salary_receipt_transaction_id == receipt_id
        )
    ).all()

    previously_allocated = sum(
        item.allocated_minor for item in previous
    )

    available_minor = min(
        max(0, original_salary_minor - previously_allocated),
        current_balance_minor,
    )

    rules = _get_active_rules(db, user_id)

    already_allocated_rule_ids = set()

    if previous:
        # A rule is processed once an outcome has been recorded,
        # whether allocated or skipped. Preview must match execution:
        # otherwise it can advertise a second attempt for a rule that
        # execution will correctly refuse to process.
        allocations = db.scalars(
            select(SplitAllocation).where(
                SplitAllocation.split_execution_id.in_(
                    [item.id for item in previous]
                )
            )
        ).all()

        already_allocated_rule_ids = {
            item.split_rule_id
            for item in allocations
            if item.split_rule_id is not None
        }

    results = []

    for rule in rules:
        if rule.id in already_allocated_rule_ids:
            continue

        destination = _destination_snapshot(db, rule, user_id)

        allocation_type = getattr(
            rule.allocation_type,
            "value",
            str(rule.allocation_type),
        )

        requested = (
            _percentage_minor(
                original_salary_minor,
                Decimal(rule.allocation_value),
            )
            if allocation_type == AllocationType.PERCENTAGE.value
            else _minor_units(Decimal(rule.allocation_value))
        )

        results.append({
            "split_rule_id": rule.id,
            "rule_name": rule.name,
            "priority": rule.priority,
            "allocation_type": allocation_type,
            "allocation_value": Decimal(rule.allocation_value),
            "destination_type": (
                destination["type"] if destination else "unavailable"
            ),
            "destination_name": (
                destination["name"] if destination else None
            ),
            "requested_minor": requested,
        })

    return {
        "salary_receipt_transaction_id": receipt.id,
        "currency_code": receipt.currency_code,
        "original_salary_minor": original_salary_minor,
        "current_salary_balance_minor": current_balance_minor,
        "previously_allocated_minor": previously_allocated,
        "available_for_this_receipt_minor": available_minor,
        "rules": results,
    }