import hashlib
from decimal import Decimal
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.journal import (
    JournalTransaction, JournalTransactionStatus, JournalTransactionType,
    LedgerEntry, LedgerEntryDirection,
)
from app.models.ledger import (
    LedgerAccount, LedgerAccountScope, LedgerAccountStatus,
    LedgerAccountType, LedgerNormalBalance,
)
from app.models.payment_event import (
    IncomingPaymentEvent, PaymentCategory, PaymentEventStatus,
    PaymentSettlementStatus,
)
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.user import User
from app.schemas.payment_event import ProviderPaymentEventRequest
from app.services.eligibility import FinancialOperation, enforce_eligibility
from app.services.ledger_posting import post_journal_transaction

from app.models.split_execution import SplitExecutionType
from app.services.split_execution import execute_split_for_salary_receipt
from app.services.notifications import create_notification

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _event_status(
    event: IncomingPaymentEvent,
    status_value: PaymentEventStatus,
    message: str | None = None,
) -> IncomingPaymentEvent:
    event.processing_status = status_value
    event.processing_error = message
    event.processed_at = utc_now()
    return event


def _platform_clearing_account(
    db: Session, provider: str, currency: str
) -> LedgerAccount:
    provider_key = hashlib.sha256(provider.encode("utf-8")).hexdigest()[:16]
    account_code = f"provider-clearing:{provider_key}:{currency}"
    account = db.scalar(
        select(LedgerAccount).where(LedgerAccount.account_code == account_code)
    )
    if account is not None:
        if (
            account.status != LedgerAccountStatus.ACTIVE
            or account.currency_code != currency
        ):
            raise ValueError("Provider clearing account is not available.")
        return account

    account = LedgerAccount(
        account_code=account_code,
        name=f"{provider} settlement clearing ({currency})",
        scope=LedgerAccountScope.PLATFORM,
        account_type=LedgerAccountType.PROVIDER_CLEARING,
        normal_balance=LedgerNormalBalance.DEBIT,
        currency_code=currency,
        user_id=None,
        status=LedgerAccountStatus.ACTIVE,
    )
    db.add(account)
    db.flush()
    return account


def _customer_salary_ledger_account(
    db: Session, salary_account: SalaryAccount
) -> LedgerAccount:
    account = db.scalar(
        select(LedgerAccount)
        .where(LedgerAccount.salary_account_id == salary_account.id)
        .with_for_update()
    )
    if account is not None:
        if (
            account.user_id != salary_account.user_id
            or account.currency_code != salary_account.currency_code
            or account.status != LedgerAccountStatus.ACTIVE
        ):
            raise ValueError("Salary ledger account is inconsistent or inactive.")
        return account

    account = LedgerAccount(
        account_code=f"salary:{salary_account.id}",
        name=f"Salary balance for account {salary_account.id}",
        scope=LedgerAccountScope.USER,
        account_type=LedgerAccountType.CUSTOMER_SALARY,
        normal_balance=LedgerNormalBalance.CREDIT,
        currency_code=salary_account.currency_code,
        user_id=salary_account.user_id,
        salary_account_id=salary_account.id,
        status=LedgerAccountStatus.ACTIVE,
    )
    db.add(account)
    db.flush()
    return account


def _process_verified_event(
    db: Session,
    *,
    provider_name: str,
    event: ProviderPaymentEventRequest,
    record: IncomingPaymentEvent,
) -> tuple[IncomingPaymentEvent, bool]:
    """Apply business checks and post the event atomically when eligible."""

    earlier = db.scalar(
        select(IncomingPaymentEvent)
        .where(
            IncomingPaymentEvent.provider_name == provider_name,
            IncomingPaymentEvent.payment_reference == event.payment_reference,
            IncomingPaymentEvent.id != record.id,
        )
        .order_by(IncomingPaymentEvent.id.desc())
        .limit(1)
        .with_for_update()
    )
    if earlier is not None and (
        earlier.account_reference != event.account_reference
        or earlier.amount_minor != event.amount_minor
        or earlier.currency_code != event.currency_code
        or earlier.payment_category != PaymentCategory(event.payment_category)
    ):
        _event_status(
            record,
            PaymentEventStatus.NEEDS_REVIEW,
            "Payment reference was reused with conflicting payment details.",
        )
        db.commit()
        db.refresh(record)
        return record, True

    existing_journal = db.scalar(
        select(JournalTransaction).where(
            JournalTransaction.source_system == provider_name,
            JournalTransaction.source_reference == event.payment_reference,
        )
    )
    if existing_journal is not None:
        record.salary_account_id = earlier.salary_account_id if earlier else None
        record.journal_transaction_id = existing_journal.id
        _event_status(record, PaymentEventStatus.DUPLICATE)
        db.commit()
        db.refresh(record)
        return record, True

    if event.settlement_status != "settled":
        if event.settlement_status == "failed":
            _event_status(
                record,
                PaymentEventStatus.IGNORED,
                "Provider reported that the payment failed.",
            )
        else:
            record.processing_status = PaymentEventStatus.RECEIVED
        db.commit()
        db.refresh(record)
        return record, True

    if event.payment_category == "other":
        _event_status(
            record,
            PaymentEventStatus.IGNORED,
            "The settled payment was not classified as salary.",
        )
        db.commit()
        db.refresh(record)
        return record, True

    if event.payment_category != "salary":
        _event_status(
            record,
            PaymentEventStatus.NEEDS_REVIEW,
            "The provider did not confirm a salary payment category.",
        )
        db.commit()
        db.refresh(record)
        return record, True

    salary_account = db.scalar(
        select(SalaryAccount)
        .where(
            SalaryAccount.provider_account_reference == event.account_reference,
            SalaryAccount.status == SalaryAccountStatus.ACTIVE,
        )
        .with_for_update()
    )
    if salary_account is None:
        _event_status(
            record,
            PaymentEventStatus.NEEDS_REVIEW,
            "No active PaySplit salary account matches the credited account.",
        )
        db.commit()
        db.refresh(record)
        return record, True

    # Re-check after acquiring the salary-account row lock so simultaneous
    # notifications for the same payment cannot create two salary receipts.
    existing_journal = db.scalar(
        select(JournalTransaction).where(
            JournalTransaction.source_system == provider_name,
            JournalTransaction.source_reference == event.payment_reference,
        )
    )
    if existing_journal is not None:
        record.salary_account_id = salary_account.id
        record.journal_transaction_id = existing_journal.id
        _event_status(record, PaymentEventStatus.DUPLICATE)
        db.commit()
        db.refresh(record)
        return record, True

    if salary_account.currency_code != event.currency_code:
        _event_status(
            record,
            PaymentEventStatus.NEEDS_REVIEW,
            "Payment currency does not match the salary account.",
        )
        db.commit()
        db.refresh(record)
        return record, True

    user = db.get(User, salary_account.user_id)
    if user is None:
        _event_status(
            record,
            PaymentEventStatus.NEEDS_REVIEW,
            "The salary account owner could not be verified.",
        )
        db.commit()
        db.refresh(record)
        return record, True

    try:
        enforce_eligibility(db, user, FinancialOperation.RECEIVE_SALARY)
    except HTTPException:
        _event_status(
            record,
            PaymentEventStatus.NEEDS_REVIEW,
            "The salary account owner is not currently eligible to receive salary.",
        )
        db.commit()
        db.refresh(record)
        return record, True

    clearing = _platform_clearing_account(
        db, provider_name, event.currency_code
    )
    customer_salary = _customer_salary_ledger_account(db, salary_account)

    payment_hash = hashlib.sha256(
        f"{provider_name}:{event.payment_reference}".encode("utf-8")
    ).hexdigest()
    transaction = JournalTransaction(
        transaction_reference=f"sal_{payment_hash[:40]}",
        transaction_type=JournalTransactionType.SALARY_RECEIPT,
        status=JournalTransactionStatus.PENDING,
        currency_code=event.currency_code,
        description="Confirmed salary payment received.",
        idempotency_scope=f"salary_receipt:{provider_name}",
        idempotency_key=payment_hash[:64],
        source_system=provider_name,
        source_reference=event.payment_reference,
        user_id=salary_account.user_id,
    )
    db.add(transaction)
    db.flush()

    db.add_all([
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=clearing.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=event.amount_minor,
            currency_code=event.currency_code,
        ),
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=customer_salary.id,
            line_number=2,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=event.amount_minor,
            currency_code=event.currency_code,
        ),
    ])
    db.flush()
    post_journal_transaction(db, transaction.id)

    record.salary_account_id = salary_account.id
    record.journal_transaction_id = transaction.id

    execution = execute_split_for_salary_receipt(
        db,
        receipt_id=transaction.id,
        user_id=salary_account.user_id,
        execution_type=SplitExecutionType.AUTOMATIC,
    )

    amount = Decimal(event.amount_minor) / Decimal(100)
    create_notification(
        db,
        user_id=salary_account.user_id,
        notification_type="salary_received",
        title="Salary payment received",
        body=(
            f"{event.currency_code} {amount:,.2f} was credited to your "
            "PaySplit Salary Account."
        ),
        deduplication_key=f"salary_received:journal:{transaction.id}",
        data={
            "journal_transaction_id": transaction.id,
            "transaction_reference": transaction.transaction_reference,
            "amount_minor": event.amount_minor,
            "currency_code": event.currency_code,
        },
    )

    _event_status(record, PaymentEventStatus.POSTED)
    db.commit()
    db.refresh(record)
    return record, True


def receive_and_process_payment_event(
    db: Session,
    *,
    provider_name: str,
    event: ProviderPaymentEventRequest,
    raw_body: bytes,
) -> tuple[IncomingPaymentEvent, bool]:
    """
    Persist a verified provider event and, only for a settled qualifying
    salary credit, post one balanced salary-receipt journal.

    Caller has already verified the provider signature. Raw bodies are
    hashed for integrity checks but never persisted.
    """
    digest = hashlib.sha256(raw_body).hexdigest()
    existing = db.scalar(
        select(IncomingPaymentEvent).where(
            IncomingPaymentEvent.provider_name == provider_name,
            IncomingPaymentEvent.event_reference == event.event_reference,
        )
    )
    if existing is not None:
        if existing.payload_sha256 != digest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Provider event reference was reused with different content.",
            )
        return existing, False

    record = IncomingPaymentEvent(
        provider_name=provider_name,
        event_reference=event.event_reference,
        event_type=event.event_type,
        payment_reference=event.payment_reference,
        account_reference=event.account_reference,
        amount_minor=event.amount_minor,
        currency_code=event.currency_code,
        settlement_status=PaymentSettlementStatus(event.settlement_status),
        payment_category=PaymentCategory(event.payment_category),
        payload_sha256=digest,
        settled_at=event.settled_at,
    )
    db.add(record)
    db.flush()

    return _process_verified_event(
        db,
        provider_name=provider_name,
        event=event,
        record=record,
    )


def reconcile_incoming_payment_event(
    db: Session,
    event_id: int,
) -> IncomingPaymentEvent:
    """
    Re-evaluate a previously verified event after an operator resolves
    an account/KYC/settlement issue. This function is for trusted internal
    jobs or an authenticated operations tool; it is not a public endpoint.
    """
    record = db.scalar(
        select(IncomingPaymentEvent)
        .where(IncomingPaymentEvent.id == event_id)
        .with_for_update()
    )
    if record is None:
        raise ValueError("Incoming payment event was not found.")

    if record.processing_status in {
        PaymentEventStatus.POSTED,
        PaymentEventStatus.DUPLICATE,
        PaymentEventStatus.IGNORED,
    }:
        return record

    settled_at = record.settled_at
    # SQLite drops timezone metadata on round-trip; the incoming provider
    # schema requires an offset, and naive persisted values are UTC here.
    if settled_at is not None and settled_at.utcoffset() is None:
        settled_at = settled_at.replace(tzinfo=timezone.utc)

    event = ProviderPaymentEventRequest(
        event_reference=record.event_reference,
        event_type=record.event_type,
        payment_reference=record.payment_reference,
        account_reference=record.account_reference,
        amount_minor=record.amount_minor,
        currency_code=record.currency_code,
        settlement_status=record.settlement_status.value,
        payment_category=record.payment_category.value,
        settled_at=settled_at,
    )
    _process_verified_event(
        db,
        provider_name=record.provider_name,
        event=event,
        record=record,
    )
    db.refresh(record)
    return record
