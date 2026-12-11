from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.services.ledger_posting import (
    JournalTransactionNotFoundError,
    JournalTransactionStateError,
    LedgerValidationError,
    post_journal_transaction,
)


class JournalReversalError(Exception):
    """Base exception for journal reversal failures."""


class JournalAlreadyReversedError(JournalReversalError):
    """Raised when a journal transaction already has a reversal."""


def reverse_journal_transaction(
    db: Session,
    original_transaction_id: int,
    *,
    idempotency_scope: str,
    idempotency_key: str,
    description: str | None = None,
) -> JournalTransaction:
    """
    Create and post a full reversal of an existing journal transaction.

    The original transaction remains unchanged.

    Every original debit becomes a reversal credit.
    Every original credit becomes a reversal debit.

    The caller owns the database transaction and MUST commit after
    success or roll back if any operation fails.

    PostgreSQL row locking serializes concurrent reversal attempts
    against the same original transaction.
    """

    if not idempotency_scope or len(idempotency_scope) > 100:
        raise ValueError(
            "idempotency_scope must contain 1–100 characters."
        )

    if not idempotency_key or len(idempotency_key) > 128:
        raise ValueError(
            "idempotency_key must contain 1–128 characters."
        )

    original = db.execute(
        select(JournalTransaction)
        .where(JournalTransaction.id == original_transaction_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).scalar_one_or_none()

    if original is None:
        raise JournalTransactionNotFoundError(
            f"Journal transaction {original_transaction_id} "
            "was not found."
        )

    if original.transaction_type == JournalTransactionType.REVERSAL:
        raise JournalTransactionStateError(
            "A reversal transaction cannot itself be reversed."
        )

    if original.status != JournalTransactionStatus.POSTED:
        raise JournalTransactionStateError(
            "Only posted journal transactions can be reversed."
        )

    existing_reversal = db.execute(
        select(JournalTransaction)
        .where(
            JournalTransaction.reversal_of_id == original.id
        )
        .with_for_update()
    ).scalar_one_or_none()

    if existing_reversal is not None:
        same_idempotency_request = (
            existing_reversal.idempotency_scope == idempotency_scope
            and existing_reversal.idempotency_key == idempotency_key
        )

        if not same_idempotency_request:
            raise JournalAlreadyReversedError(
                "This journal transaction has already been reversed."
            )

        if existing_reversal.status == JournalTransactionStatus.POSTED:
            return existing_reversal

        if existing_reversal.status != JournalTransactionStatus.PENDING:
            raise JournalTransactionStateError(
                "The existing reversal is not in a postable state."
            )

        return post_journal_transaction(
            db,
            existing_reversal.id,
            allow_inactive_accounts=True,
        )

    original_entries = list(
        db.execute(
            select(LedgerEntry)
            .where(
                LedgerEntry.journal_transaction_id == original.id
            )
            .order_by(LedgerEntry.line_number)
        ).scalars().all()
    )

    if len(original_entries) < 2:
        raise LedgerValidationError(
            "The original transaction does not contain enough "
            "ledger entries to reverse."
        )

    reversal = JournalTransaction(
        transaction_reference=f"REV-{uuid4().hex.upper()}",
        transaction_type=JournalTransactionType.REVERSAL,
        status=JournalTransactionStatus.PENDING,
        currency_code=original.currency_code,
        description=(
            description
            or f"Reversal of {original.transaction_reference}"
        ),
        idempotency_scope=idempotency_scope,
        idempotency_key=idempotency_key,
        reversal_of_id=original.id,
        user_id=original.user_id,
    )

    db.add(reversal)
    db.flush()

    for original_entry in original_entries:
        if original_entry.direction == LedgerEntryDirection.DEBIT:
            reversal_direction = LedgerEntryDirection.CREDIT
        elif original_entry.direction == LedgerEntryDirection.CREDIT:
            reversal_direction = LedgerEntryDirection.DEBIT
        else:
            raise LedgerValidationError(
                f"Original ledger entry {original_entry.id} "
                "has an invalid direction."
            )

        db.add(
            LedgerEntry(
                journal_transaction_id=reversal.id,
                ledger_account_id=original_entry.ledger_account_id,
                line_number=original_entry.line_number,
                direction=reversal_direction,
                amount_minor=original_entry.amount_minor,
                currency_code=original_entry.currency_code,
            )
        )

    db.flush()

    return post_journal_transaction(
        db,
        reversal.id,
        allow_inactive_accounts=True,
    )