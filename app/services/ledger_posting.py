from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import (
    LedgerAccount,
    LedgerAccountScope,
    LedgerAccountStatus,
    LedgerAccountType,
)
from app.models.salary_account import (
    SalaryAccount,
    SalaryAccountStatus,
)
from app.models.destinations import Wallet


class LedgerPostingError(Exception):
    """Base exception for ledger posting failures."""


class JournalTransactionNotFoundError(LedgerPostingError):
    """Raised when the requested journal transaction does not exist."""


class JournalTransactionStateError(LedgerPostingError):
    """Raised when a transaction cannot be posted in its current state."""


class LedgerValidationError(LedgerPostingError):
    """Raised when a journal or its ledger entries fail validation."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_account_ownership(
    db: Session,
    transaction: JournalTransaction,
    account: LedgerAccount,
    *,
    allow_inactive_linked_records: bool = False,
) -> None:
    """
    Confirm that a user-scoped ledger account belongs to the
    journal transaction's user and its linked financial record.

    Platform accounts are not owned by individual users.
    """

    if account.scope == LedgerAccountScope.PLATFORM:
        if account.user_id is not None:
            raise LedgerValidationError(
                f"Platform ledger account {account.id} "
                "must not have a user owner."
            )
        return

    if account.scope != LedgerAccountScope.USER:
        raise LedgerValidationError(
            f"Ledger account {account.id} has an unsupported scope."
        )

    if transaction.user_id is None:
        raise LedgerValidationError(
            "A transaction using a user-owned ledger account "
            "must have a user_id."
        )

    if account.user_id != transaction.user_id:
        raise LedgerValidationError(
            f"Ledger account {account.id} does not belong "
            "to the journal transaction user."
        )

    if account.account_type == LedgerAccountType.CUSTOMER_WALLET:
        wallet = db.execute(
            select(Wallet).where(Wallet.id == account.wallet_id)
        ).scalar_one_or_none()

        if wallet is None:
            raise LedgerValidationError(
                f"Wallet linked to ledger account {account.id} "
                "does not exist."
            )

        if wallet.user_id != transaction.user_id:
            raise LedgerValidationError(
                f"Wallet linked to ledger account {account.id} "
                "belongs to another user."
            )
        if wallet.currency_code != account.currency_code:
            raise LedgerValidationError(
                f"Wallet linked to ledger account {account.id} "
                "uses a different currency."
            )

        if (
            wallet.archived_at is not None
            and not allow_inactive_linked_records
        ):
            raise LedgerValidationError(
                f"Wallet linked to ledger account {account.id} "
                "has been archived."
            )

    elif account.account_type == LedgerAccountType.CUSTOMER_SALARY:
        salary_account = db.execute(
            select(SalaryAccount).where(
                SalaryAccount.id == account.salary_account_id
            )
        ).scalar_one_or_none()

        if salary_account is None:
            raise LedgerValidationError(
                f"Salary account linked to ledger account "
                f"{account.id} does not exist."
            )

        if salary_account.user_id != transaction.user_id:
            raise LedgerValidationError(
                f"Salary account linked to ledger account "
                f"{account.id} belongs to another user."
            )
        if salary_account.currency_code != account.currency_code:
            raise LedgerValidationError(
                f"Salary account linked to ledger account "
                f"{account.id} uses a different currency."
            )

        if (
            salary_account.status != SalaryAccountStatus.ACTIVE
            and not allow_inactive_linked_records
            ):
            raise LedgerValidationError(
                f"Salary account linked to ledger account "
                f"{account.id} is not active."
                )

    else:
        raise LedgerValidationError(
            f"User ledger account {account.id} has an "
            "unsupported account type."
        )


def _validate_journal_entries(
    db: Session,
    transaction: JournalTransaction,
    *,
    allow_inactive_accounts: bool = False,
) -> list[LedgerEntry]:
    """
    Validate the journal entries and all referenced ledger accounts.

    Returns the validated entries. Does not modify balances.
    """

    entries = list(
        db.execute(
            select(LedgerEntry)
            .where(
                LedgerEntry.journal_transaction_id == transaction.id
            )
            .order_by(LedgerEntry.line_number)
            .with_for_update()
        ).scalars().all()
    )

    if len(entries) < 2:
        raise LedgerValidationError(
            "A journal transaction must contain at least "
            "two ledger entries."
        )

    debit_total = 0
    credit_total = 0
    account_ids = set()

    for entry in entries:
        if entry.amount_minor <= 0:
            raise LedgerValidationError(
                f"Ledger entry {entry.id} must have a positive amount."
            )

        if entry.currency_code != transaction.currency_code:
            raise LedgerValidationError(
                f"Ledger entry {entry.id} currency does not match "
                "the journal transaction currency."
            )

        if entry.direction == LedgerEntryDirection.DEBIT:
            debit_total += entry.amount_minor

        elif entry.direction == LedgerEntryDirection.CREDIT:
            credit_total += entry.amount_minor

        else:
            raise LedgerValidationError(
                f"Ledger entry {entry.id} has an invalid direction."
            )

        account_ids.add(entry.ledger_account_id)

    if debit_total != credit_total:
        raise LedgerValidationError(
            "Journal transaction is not balanced: "
            f"debits={debit_total}, credits={credit_total}."
        )

    accounts = list(
        db.execute(
            select(LedgerAccount)
            .where(LedgerAccount.id.in_(account_ids))
            .order_by(LedgerAccount.id)
            .with_for_update()
        ).scalars().all()
    )

    accounts_by_id = {
        account.id: account
        for account in accounts
    }

    if len(accounts_by_id) != len(account_ids):
        raise LedgerValidationError(
            "One or more ledger accounts referenced by the "
            "journal transaction do not exist."
        )

    for entry in entries:
        account = accounts_by_id[entry.ledger_account_id]

        if (
            account.status != LedgerAccountStatus.ACTIVE
            and not allow_inactive_accounts
            ):
            raise LedgerValidationError(
                f"Ledger account {account.id} is not active."
                )

        if account.currency_code != transaction.currency_code:
            raise LedgerValidationError(
                f"Ledger account {account.id} currency does not "
                "match the journal transaction currency."
            )

        _validate_account_ownership(
            db=db,
            transaction=transaction,
            account=account,
            allow_inactive_linked_records=allow_inactive_accounts,
        )

    return entries


def post_journal_transaction(
    db: Session,
    transaction_id: int,
    *,
    allow_inactive_accounts: bool = False,
) -> JournalTransaction:
    """
    Validate and prepare a pending journal transaction for posting.

    The caller owns the database transaction and MUST commit after
    this function succeeds or roll back if any subsequent operation
    fails.

    PostgreSQL SELECT FOR UPDATE locks serialize concurrent attempts
    to post the same journal transaction. Locks remain held until
    the caller commits or rolls back.

    An already-posted transaction is returned unchanged, making
    repeated posting requests idempotent.
    """

    transaction = db.execute(
        select(JournalTransaction)
        .where(JournalTransaction.id == transaction_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).scalar_one_or_none()

    if transaction is None:
        raise JournalTransactionNotFoundError(
            f"Journal transaction {transaction_id} was not found."
        )

    if transaction.status == JournalTransactionStatus.POSTED:
        return transaction

    if transaction.status != JournalTransactionStatus.PENDING:
        raise JournalTransactionStateError(
            "Only pending journal transactions can be posted."
        )

    _validate_journal_entries(
    db=db,
    transaction=transaction,
    allow_inactive_accounts=allow_inactive_accounts,
    )

    transaction.status = JournalTransactionStatus.POSTED
    transaction.posted_at = utc_now()

    db.flush()

    return transaction