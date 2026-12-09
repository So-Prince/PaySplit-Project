from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_eligibility
from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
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
    # The journal is balanced, but a transaction may contain multiple
    # debit lines (for example, a principal amount plus other components).
    # Summing one side gives the complete journal amount without counting
    # both the debit and credit sides twice.
    amount = db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0)).where(
            LedgerEntry.journal_transaction_id == transaction_id,
            LedgerEntry.direction == LedgerEntryDirection.DEBIT,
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
    search: str | None = Query(default=None, min_length=1, max_length=100),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(
        require_eligibility(FinancialOperation.VIEW_DASHBOARD)
    ),
    db: Session = Depends(get_db),
):
    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(status_code=422, detail="from_date must not be later than to_date.")

    statement = select(JournalTransaction).where(
        JournalTransaction.user_id == current_user.id
    )

    if transaction_type is not None:
        statement = statement.where(
            JournalTransaction.transaction_type == JournalTransactionType(transaction_type.value)
        )
    if transaction_status is not None:
        statement = statement.where(
            JournalTransaction.status == JournalTransactionStatus(transaction_status.value)
        )
    if search:
        term = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                JournalTransaction.transaction_reference.ilike(term),
                JournalTransaction.description.ilike(term),
            )
        )
    if from_date is not None:
        statement = statement.where(JournalTransaction.created_at >= from_date)
    if to_date is not None:
        statement = statement.where(JournalTransaction.created_at <= to_date)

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

    # Return only the user's own ledger lines. Platform balancing
    # accounts and their internal identifiers are never exposed.
    entries = db.execute(
        select(
            LedgerEntry.line_number,
            LedgerEntry.direction,
            LedgerEntry.amount_minor,
            LedgerEntry.currency_code,
            LedgerAccount.account_type,
        )
        .join(LedgerAccount, LedgerAccount.id == LedgerEntry.ledger_account_id)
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
