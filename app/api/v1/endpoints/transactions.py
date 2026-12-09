from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_eligibility
from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
)
from app.models.ledger import LedgerAccount, LedgerAccountScope
from app.models.user import User
from app.schemas.transactions import (
    TransactionDetail,
    TransactionListItem,
    TransactionStatusFilter,
    TransactionTypeFilter,
)
from app.services.eligibility import FinancialOperation


router = APIRouter(prefix="/transactions", tags=["Transactions"])


def _transaction_amount(db: Session, transaction_id: int) -> int:
    # Every current customer transaction has balanced ledger lines.
    # MAX returns the single transaction amount without double-counting
    # the debit and credit sides of the same journal.
    amount = db.scalar(
        select(func.max(LedgerEntry.amount_minor)).where(
            LedgerEntry.journal_transaction_id == transaction_id
        )
    )
    return int(amount or 0)


def _list_item(db: Session, transaction: JournalTransaction) -> dict:
    return {
        "id": transaction.id,
        "transaction_reference": transaction.transaction_reference,
        "transaction_type": transaction.transaction_type.value,
        "status": transaction.status.value,
        "currency_code": transaction.currency_code,
        "amount_minor": _transaction_amount(db, transaction.id),
        "description": transaction.description,
        "failure_code": transaction.failure_code,
        "failure_message": transaction.failure_message,
        "created_at": transaction.created_at,
        "posted_at": transaction.posted_at,
    }


@router.get("", response_model=list[TransactionListItem])
def list_transactions(
    transaction_type: TransactionTypeFilter | None = Query(default=None),
    transaction_status: TransactionStatusFilter | None = Query(default=None, alias="status"),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(
        require_eligibility(FinancialOperation.VIEW_DASHBOARD)
    ),
    db: Session = Depends(get_db),
):
    statement = select(JournalTransaction).where(
        JournalTransaction.user_id == current_user.id
    )

    if transaction_type is not None:
        statement = statement.where(
            JournalTransaction.transaction_type == JournalTransactionType(
                transaction_type.value
            )
        )
    if transaction_status is not None:
        statement = statement.where(
            JournalTransaction.status == JournalTransactionStatus(
                transaction_status.value
            )
        )

    transactions = db.scalars(
        statement.order_by(
            JournalTransaction.created_at.desc(),
            JournalTransaction.id.desc(),
        ).limit(limit).offset(offset)
    ).all()

    return [_list_item(db, item) for item in transactions]


@router.get("/{transaction_id}", response_model=TransactionDetail)
def get_transaction(
    transaction_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.VIEW_DASHBOARD)
    ),
    db: Session = Depends(get_db),
):
    transaction = db.scalar(
        select(JournalTransaction).where(
            JournalTransaction.id == transaction_id,
            JournalTransaction.user_id == current_user.id,
        )
    )
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found.")

    # Expose only the authenticated user's ledger lines. Platform
    # balancing accounts and their internal identifiers stay private.
    entries = db.execute(
        select(
            LedgerEntry.line_number,
            LedgerEntry.direction,
            LedgerEntry.amount_minor,
            LedgerEntry.currency_code,
            LedgerAccount.account_type,
        )
        .join(
            LedgerAccount,
            LedgerAccount.id == LedgerEntry.ledger_account_id,
        )
        .where(
            LedgerEntry.journal_transaction_id == transaction.id,
            LedgerAccount.scope == LedgerAccountScope.USER,
            LedgerAccount.user_id == current_user.id,
        )
        .order_by(LedgerEntry.line_number)
    ).all()

    data = _list_item(db, transaction)
    data["entries"] = [
        {
            "line_number": row.line_number,
            "direction": row.direction.value,
            "amount_minor": row.amount_minor,
            "currency_code": row.currency_code,
            "account_type": row.account_type.value,
        }
        for row in entries
    ]
    return data
