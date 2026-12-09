from dataclasses import dataclass

from sqlalchemy import and_, case, func, select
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
    LedgerNormalBalance,
)


class LedgerBalanceError(Exception):
    """Base exception for ledger balance errors."""


class LedgerAccountNotFoundError(LedgerBalanceError):
    """Raised when a ledger account cannot be found."""


class LedgerAccountAccessError(LedgerBalanceError):
    """Raised when a user attempts to access another user's account."""


@dataclass(frozen=True)
class LedgerAccountBalance:
    account_id: int
    account_code: str
    account_name: str
    currency_code: str
    normal_balance: LedgerNormalBalance
    total_debits_minor: int
    total_credits_minor: int
    balance_minor: int


def _calculate_balance(
    normal_balance: LedgerNormalBalance,
    total_debits_minor: int,
    total_credits_minor: int,
) -> int:
    """
    Calculate an account's balance using its normal balance.

    Debit-normal:
        debits - credits

    Credit-normal:
        credits - debits
    """

    if normal_balance == LedgerNormalBalance.DEBIT:
        return total_debits_minor - total_credits_minor

    if normal_balance == LedgerNormalBalance.CREDIT:
        return total_credits_minor - total_debits_minor

    raise LedgerBalanceError("Unsupported ledger normal balance.")


def get_ledger_account_balance(
    db: Session,
    account_id: int,
    *,
    user_id: int | None = None,
) -> LedgerAccountBalance:
    """
    Calculate the balance of one ledger account.

    Only entries belonging to POSTED journal transactions
    are included.

    If user_id is provided, the account must belong to that user.
    This prevents cross-user account access.
    """

    account = db.execute(
        select(LedgerAccount).where(
            LedgerAccount.id == account_id
        )
    ).scalar_one_or_none()

    if account is None:
        raise LedgerAccountNotFoundError(
            f"Ledger account {account_id} was not found."
        )

    if user_id is not None:
        if (
            account.scope != LedgerAccountScope.USER
            or account.user_id != user_id
        ):
            raise LedgerAccountAccessError(
                "You do not have access to this ledger account."
            )

    debit_expression = func.coalesce(
        func.sum(
            case(
                (
                    LedgerEntry.direction == LedgerEntryDirection.DEBIT,
                    LedgerEntry.amount_minor,
                ),
                else_=0,
            )
        ),
        0,
    )

    credit_expression = func.coalesce(
        func.sum(
            case(
                (
                    LedgerEntry.direction == LedgerEntryDirection.CREDIT,
                    LedgerEntry.amount_minor,
                ),
                else_=0,
            )
        ),
        0,
    )

    totals = db.execute(
        select(
            debit_expression.label("total_debits"),
            credit_expression.label("total_credits"),
        )
        .select_from(LedgerEntry)
        .join(
            JournalTransaction,
            JournalTransaction.id
            == LedgerEntry.journal_transaction_id,
        )
        .where(
            LedgerEntry.ledger_account_id == account.id,
            JournalTransaction.status
            == JournalTransactionStatus.POSTED,
        )
    ).one()

    total_debits = int(totals.total_debits or 0)
    total_credits = int(totals.total_credits or 0)

    balance = _calculate_balance(
        normal_balance=account.normal_balance,
        total_debits_minor=total_debits,
        total_credits_minor=total_credits,
    )

    return LedgerAccountBalance(
        account_id=account.id,
        account_code=account.account_code,
        account_name=account.name,
        currency_code=account.currency_code,
        normal_balance=account.normal_balance,
        total_debits_minor=total_debits,
        total_credits_minor=total_credits,
        balance_minor=balance,
    )


def get_user_ledger_account_balances(
    db: Session,
    user_id: int,
) -> list[LedgerAccountBalance]:
    """
    Calculate balances for all ledger accounts belonging to a user.

    Accounts with no posted entries are returned with zero balances.
    Closed accounts are included to preserve financial history.
    """

    debit_expression = func.coalesce(
        func.sum(
            case(
                (
                    LedgerEntry.direction == LedgerEntryDirection.DEBIT,
                    LedgerEntry.amount_minor,
                ),
                else_=0,
            )
        ),
        0,
    )

    credit_expression = func.coalesce(
        func.sum(
            case(
                (
                    LedgerEntry.direction == LedgerEntryDirection.CREDIT,
                    LedgerEntry.amount_minor,
                ),
                else_=0,
            )
        ),
        0,
    )

    posted_totals = (
        select(
            LedgerEntry.ledger_account_id.label("account_id"),
            debit_expression.label("total_debits"),
            credit_expression.label("total_credits"),
        )
        .join(
            JournalTransaction,
            JournalTransaction.id
            == LedgerEntry.journal_transaction_id,
        )
        .where(
            JournalTransaction.status
            == JournalTransactionStatus.POSTED,
        )
        .group_by(LedgerEntry.ledger_account_id)
        .subquery()
    )

    rows = db.execute(
        select(
            LedgerAccount,
            posted_totals.c.total_debits,
            posted_totals.c.total_credits,
        )
        .outerjoin(
            posted_totals,
            posted_totals.c.account_id == LedgerAccount.id,
        )
        .where(
            LedgerAccount.scope == LedgerAccountScope.USER,
            LedgerAccount.user_id == user_id,
        )
        .order_by(LedgerAccount.id)
    ).all()

    balances = []

    for account, debit_total, credit_total in rows:
        total_debits = int(debit_total or 0)
        total_credits = int(credit_total or 0)

        balance = _calculate_balance(
            normal_balance=account.normal_balance,
            total_debits_minor=total_debits,
            total_credits_minor=total_credits,
        )

        balances.append(
            LedgerAccountBalance(
                account_id=account.id,
                account_code=account.account_code,
                account_name=account.name,
                currency_code=account.currency_code,
                normal_balance=account.normal_balance,
                total_debits_minor=total_debits,
                total_credits_minor=total_credits,
                balance_minor=balance,
            )
        )

    return balances