import csv
import io
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, or_, select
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
from app.models.split_execution import SplitAllocation, SplitExecution
from app.models.user import User
from app.schemas.transactions import (
    TransactionDetail,
    TransactionListItem,
    TransactionStatusFilter,
    TransactionTypeFilter,
    TransactionReceipt,
)
from app.services.eligibility import FinancialOperation
from app.services.product_analytics import record_product_event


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


def _user_ledger_totals(
    db: Session,
    *,
    transaction_id: int,
    user_id: int,
) -> tuple[int, int]:
    """Return debit and credit totals from this user's ledger accounts only."""
    totals = db.execute(
        select(
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.direction == LedgerEntryDirection.DEBIT,
                         LedgerEntry.amount_minor),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (LedgerEntry.direction == LedgerEntryDirection.CREDIT,
                         LedgerEntry.amount_minor),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .select_from(LedgerEntry)
        .join(LedgerAccount, LedgerAccount.id == LedgerEntry.ledger_account_id)
        .where(
            LedgerEntry.journal_transaction_id == transaction_id,
            LedgerAccount.scope == LedgerAccountScope.USER,
            LedgerAccount.user_id == user_id,
        )
    ).one()
    return int(totals[0] or 0), int(totals[1] or 0)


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



def _filtered_transaction_statement(
    *,
    user_id: int,
    transaction_type: TransactionTypeFilter | None,
    transaction_status: TransactionStatusFilter | None,
    search: str | None,
    from_date: datetime | None,
    to_date: datetime | None,
):
    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(
            status_code=422,
            detail="from_date must not be later than to_date.",
        )

    statement = select(JournalTransaction).where(
        JournalTransaction.user_id == user_id
    )
    if transaction_type is not None:
        statement = statement.where(
            JournalTransaction.transaction_type
            == JournalTransactionType(transaction_type.value)
        )
    if transaction_status is not None:
        statement = statement.where(
            JournalTransaction.status
            == JournalTransactionStatus(transaction_status.value)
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
    return statement


def _safe_csv_text(value: str | None) -> str:
    """Prevent spreadsheet formula execution when CSV text is opened."""
    if value is None:
        return ""
    value = str(value)
    if value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@router.get("/export.csv")
def export_transactions_csv(
    transaction_type: TransactionTypeFilter | None = Query(default=None),
    transaction_status: TransactionStatusFilter | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, min_length=1, max_length=100),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    limit: int = Query(default=10000, ge=1, le=10000),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(
        require_eligibility(FinancialOperation.VIEW_DASHBOARD)
    ),
    db: Session = Depends(get_db),
):
    """Export the authenticated user's filtered transaction history as CSV."""
    statement = _filtered_transaction_statement(
        user_id=current_user.id,
        transaction_type=transaction_type,
        transaction_status=transaction_status,
        search=search,
        from_date=from_date,
        to_date=to_date,
    )
    transactions = db.scalars(
        statement.order_by(
            JournalTransaction.created_at.desc(),
            JournalTransaction.id.desc(),
        ).limit(limit).offset(offset)
    ).all()

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "transaction_reference",
        "transaction_type",
        "status",
        "currency_code",
        "amount_minor",
        "user_debit_minor",
        "user_credit_minor",
        "description",
        "created_at",
        "posted_at",
    ])
    for transaction in transactions:
        item = _list_item(db, transaction)
        user_debit_minor, user_credit_minor = _user_ledger_totals(
            db,
            transaction_id=transaction.id,
            user_id=current_user.id,
        )
        writer.writerow([
            _safe_csv_text(item["transaction_reference"]),
            _safe_csv_text(item["transaction_type"]),
            _safe_csv_text(item["status"]),
            _safe_csv_text(item["currency_code"]),
            item["amount_minor"],
            user_debit_minor,
            user_credit_minor,
            _safe_csv_text(item["description"]),
            item["created_at"].isoformat() if item["created_at"] else "",
            item["posted_at"].isoformat() if item["posted_at"] else "",
        ])

    content = output.getvalue()
    output.close()
    filename = f"paysplit-transactions-{datetime.now(timezone.utc):%Y%m%d}.csv"
    return StreamingResponse(
        iter([content]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{transaction_id}/receipt", response_model=TransactionReceipt)
def get_transaction_receipt(
    transaction_id: int,
    current_user: User = Depends(
        require_eligibility(FinancialOperation.VIEW_DASHBOARD)
    ),
    db: Session = Depends(get_db),
):
    """Return a receipt with user-owned ledger lines and split snapshots."""
    detail = get_transaction(
        transaction_id=transaction_id,
        current_user=current_user,
        db=db,
    )
    data = dict(detail)
    data["receipt_issued_at"] = datetime.now(timezone.utc)
    data["split_execution"] = None

    if detail["transaction_type"] == JournalTransactionType.SALARY_RECEIPT.value:
        execution = db.scalar(
            select(SplitExecution).where(
                SplitExecution.salary_receipt_transaction_id == transaction_id,
                SplitExecution.user_id == current_user.id,
            ).order_by(SplitExecution.created_at.desc(), SplitExecution.id.desc())
        )
        if execution is not None:
            allocations = db.scalars(
                select(SplitAllocation)
                .join(
                    SplitExecution,
                    SplitExecution.id == SplitAllocation.split_execution_id,
                )
                .where(
                    SplitExecution.id == execution.id,
                    SplitExecution.user_id == current_user.id,
                )
                .order_by(SplitAllocation.priority_snapshot, SplitAllocation.id)
            ).all()
            data["split_execution"] = {
                "id": execution.id,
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
                        "rule_name": allocation.rule_name_snapshot,
                        "allocation_type": allocation.allocation_type_snapshot,
                        "allocation_value": str(allocation.allocation_value_snapshot),
                        "priority": allocation.priority_snapshot,
                        "destination_type": allocation.destination_type,
                        "destination_name": allocation.destination_name_snapshot,
                        "requested_minor": allocation.requested_minor,
                        "available_minor": allocation.available_minor,
                        "allocated_minor": allocation.allocated_minor,
                        "status": allocation.status.value,
                        "skip_reason": allocation.skip_reason,
                    }
                    for allocation in allocations
                ],
            }
    record_product_event(
        db,
        event_name="receipt_delivery_attempt",
        user_id=current_user.id,
        entity_type="journal_transaction",
        entity_id=transaction_id,
        properties={"outcome": "success"},
    )
    db.commit()
    return data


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
