from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.destinations import Beneficiary, Wallet
from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import LedgerAccount, LedgerAccountScope
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.split_execution import SplitAllocation, SplitExecution
from app.models.split_rule import SplitRule
from app.models.user import User
from app.models.verification import (
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)
from app.schemas.admin_customers import (
    AdminCustomerDetail,
    AdminCustomerListItem,
    AdminCustomerPage,
    AdminCustomerSummary,
    AdminSalaryTransactionDetail,
    AdminSalaryTransactionItem,
    AdminSalaryTransactionPage,
    AdminSplitExecutionPage,
)
from app.services.admin_audit import record_admin_audit
from app.api.v1.endpoints.admin import (
    enforce_admin_network,
    require_admin_roles,
)
from app.services.eligibility import get_latest_verification
from app.services.rate_limiting import rate_limit

router = APIRouter(
    prefix="/admin",
    tags=["Administrator Customer and Salary Operations"],
    dependencies=[
        Depends(enforce_admin_network),
        Depends(rate_limit("admin_api", limit=120, window_seconds=60)),
    ],
)

READ_ROLES = (
    "support_read_only",
    "operations",
    "compliance",
    "finance",
    "super_admin",
)
FINANCIAL_READ_ROLES = (
    "operations",
    "compliance",
    "finance",
    "super_admin",
)


def _enum_value(value):
    return value.value if hasattr(value, "value") else str(value)


def _verification_is_approved(record: VerificationRecord | None) -> bool:
    return bool(
        record
        and record.provider_name == "dojah"
        and record.status == VerificationStatus.APPROVED
        and (
            not record.liveness_required
            or record.liveness_status == LivenessStatus.APPROVED
        )
    )


def _customer_eligibility(
    user: User,
    verification: VerificationRecord | None,
    salary_account: SalaryAccount | None,
) -> tuple[bool, str | None]:
    if not user.is_active:
        return False, "customer_account_inactive"
    if not user.is_email_verified:
        return False, "email_not_verified"
    if verification is None:
        return False, "dojah_verification_not_started"
    if verification.status != VerificationStatus.APPROVED:
        return False, f"verification_{_enum_value(verification.status)}"
    if (
        verification.liveness_required
        and verification.liveness_status != LivenessStatus.APPROVED
    ):
        return False, "liveness_not_approved"
    if salary_account is None:
        return False, "salary_account_not_provisioned"
    if salary_account.status != SalaryAccountStatus.ACTIVE:
        return False, f"salary_account_{_enum_value(salary_account.status)}"
    return True, None


def _latest_salary_account(db: Session, user_id: int) -> SalaryAccount | None:
    return db.scalar(
        select(SalaryAccount)
        .where(SalaryAccount.user_id == user_id)
        .order_by(SalaryAccount.created_at.desc(), SalaryAccount.id.desc())
        .limit(1)
    )


def _customer_list_item(db: Session, user: User) -> dict:
    verification = get_latest_verification(db, user.id)
    salary_account = _latest_salary_account(db, user.id)
    eligible, reason = _customer_eligibility(user, verification, salary_account)
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "phone_number": user.phone_number,
        "country_code": user.country_code,
        "is_active": user.is_active,
        "is_email_verified": user.is_email_verified,
        "verification_status": (
            _enum_value(verification.status) if verification else "not_started"
        ),
        "liveness_status": (
            _enum_value(verification.liveness_status)
            if verification else "not_started"
        ),
        "salary_account_status": (
            _enum_value(salary_account.status) if salary_account else None
        ),
        "salary_account_eligible": eligible,
        "salary_account_ineligibility_reason": reason,
        "created_at": user.created_at.isoformat(),
    }


def _audit_read(
    db: Session,
    *,
    admin,
    request: Request,
    action: str,
    resource: str,
    result_count: int,
    target_id: int | None = None,
) -> None:
    record_admin_audit(
        db,
        admin_id=admin.id,
        action=action,
        purpose_code="customer_financial_review",
        outcome="success",
        target_type="customer" if target_id is not None else None,
        target_id=str(target_id) if target_id is not None else None,
        request_id=request.headers.get("x-request-id"),
        metadata={
            "role": admin.role,
            "resource": resource,
            "result_count": result_count,
        },
    )
    db.commit()


def _transaction_amount(db: Session, transaction_id: int) -> int:
    amount = db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0)).where(
            LedgerEntry.journal_transaction_id == transaction_id,
            LedgerEntry.direction == LedgerEntryDirection.DEBIT,
        )
    )
    return int(amount or 0)


def _salary_transaction_item(db: Session, transaction: JournalTransaction) -> dict:
    return {
        "id": transaction.id,
        "user_id": transaction.user_id,
        "transaction_reference": transaction.transaction_reference,
        "transaction_type": _enum_value(transaction.transaction_type),
        "status": _enum_value(transaction.status),
        "currency_code": transaction.currency_code,
        "amount_minor": _transaction_amount(db, transaction.id),
        "source_system": transaction.source_system,
        "provider_reference": transaction.source_reference,
        "failure_code": transaction.failure_code,
        "created_at": transaction.created_at.isoformat(),
        "posted_at": transaction.posted_at.isoformat() if transaction.posted_at else None,
    }


@router.get(
    "/customers/summary",
    response_model=AdminCustomerSummary,
)
def admin_customer_summary(
    request: Request,
    admin=Depends(require_admin_roles(*READ_ROLES)),
    db: Session = Depends(get_db),
):
    total = int(db.scalar(select(func.count(User.id))) or 0)
    latest_verification_id = (
        select(VerificationRecord.id)
        .where(
            VerificationRecord.user_id == User.id,
            VerificationRecord.provider_name == "dojah",
        )
        .order_by(VerificationRecord.created_at.desc(), VerificationRecord.id.desc())
        .limit(1)
        .correlate(User)
        .scalar_subquery()
    )
    verified = int(db.scalar(
        select(func.count(User.id))
        .join(VerificationRecord, VerificationRecord.id == latest_verification_id)
        .where(
            VerificationRecord.status == VerificationStatus.APPROVED,
            (
                (VerificationRecord.liveness_required.is_(False))
                | (VerificationRecord.liveness_status == LivenessStatus.APPROVED)
            ),
        )
    ) or 0)

    salary_rows = db.execute(
        select(
            JournalTransaction.currency_code,
            func.coalesce(func.sum(LedgerEntry.amount_minor), 0),
        )
        .join(
            LedgerEntry,
            LedgerEntry.journal_transaction_id == JournalTransaction.id,
        )
        .where(
            JournalTransaction.transaction_type == JournalTransactionType.SALARY_RECEIPT,
            JournalTransaction.status == JournalTransactionStatus.POSTED,
            LedgerEntry.direction == LedgerEntryDirection.DEBIT,
        )
        .group_by(JournalTransaction.currency_code)
    ).all()
    salary_totals = {str(currency): int(amount or 0) for currency, amount in salary_rows}

    _audit_read(
        db, admin=admin, request=request,
        action="admin.customers.summary.read",
        resource="customer_summary", result_count=total,
    )
    return AdminCustomerSummary(
        customers_total=total,
        customers_verified=verified,
        customers_unverified=max(total - verified, 0),
        confirmed_salary_receipts_by_currency=salary_totals,
    )


@router.get("/customers", response_model=AdminCustomerPage)
def list_admin_customers(
    request: Request,
    search: str | None = Query(default=None, min_length=1, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    admin=Depends(require_admin_roles(*READ_ROLES)),
    db: Session = Depends(get_db),
):
    statement = select(User)
    if search:
        term = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                User.email.ilike(term),
                User.first_name.ilike(term),
                User.last_name.ilike(term),
                User.phone_number.ilike(term),
            )
        )
    total_statement = select(func.count()).select_from(statement.subquery())
    total = int(db.scalar(total_statement) or 0)
    users = db.scalars(
        statement.order_by(User.created_at.desc(), User.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()

    items = [_customer_list_item(db, user) for user in users]

    _audit_read(
        db, admin=admin, request=request,
        action="admin.customers.list.read",
        resource="customer_directory", result_count=len(items),
    )
    return AdminCustomerPage(items=items, limit=limit, offset=offset, total=total)


@router.get("/customers/{user_id}", response_model=AdminCustomerDetail)
def get_admin_customer(
    user_id: int,
    request: Request,
    admin=Depends(require_admin_roles(*READ_ROLES)),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Customer not found.")

    verification = get_latest_verification(db, user.id)
    accounts = db.scalars(
        select(SalaryAccount)
        .where(SalaryAccount.user_id == user.id)
        .order_by(SalaryAccount.created_at.desc(), SalaryAccount.id.desc())
    ).all()
    wallets = db.scalars(
        select(Wallet).where(Wallet.user_id == user.id)
        .order_by(Wallet.created_at, Wallet.id)
    ).all()
    beneficiaries = db.scalars(
        select(Beneficiary).where(Beneficiary.user_id == user.id)
        .order_by(Beneficiary.created_at, Beneficiary.id)
    ).all()
    rules = db.scalars(
        select(SplitRule).where(SplitRule.user_id == user.id)
        .order_by(SplitRule.priority, SplitRule.created_at, SplitRule.id)
    ).all()

    wallet_by_id = {row.id: row for row in wallets}
    beneficiary_by_id = {row.id: row for row in beneficiaries}
    rule_items = []
    for rule in rules:
        destination = None
        if rule.wallet_id is not None:
            wallet = wallet_by_id.get(rule.wallet_id)
            if wallet:
                destination = {
                    "type": "wallet",
                    "id": wallet.id,
                    "name": wallet.name,
                    "category": _enum_value(wallet.category),
                }
        elif rule.beneficiary_id is not None:
            beneficiary = beneficiary_by_id.get(rule.beneficiary_id)
            if beneficiary:
                destination = {
                    "type": "beneficiary",
                    "id": beneficiary.id,
                    "name": beneficiary.name,
                    "category": _enum_value(beneficiary.category),
                    "bank_name": beneficiary.bank_name,
                    "account_number_masked": f"****{beneficiary.account_number_last4}",
                }
        rule_items.append({
            "id": rule.id,
            "name": rule.name,
            "allocation_type": _enum_value(rule.allocation_type),
            "allocation_value": str(rule.allocation_value),
            "priority": rule.priority,
            "status": _enum_value(rule.status),
            "archived_at": rule.archived_at.isoformat() if rule.archived_at else None,
            "created_at": rule.created_at.isoformat(),
            "destination": destination,
        })

    salary_transactions = db.scalars(
        select(JournalTransaction)
        .where(
            JournalTransaction.user_id == user.id,
            JournalTransaction.transaction_type == JournalTransactionType.SALARY_RECEIPT,
        )
        .order_by(JournalTransaction.created_at.desc(), JournalTransaction.id.desc())
        .limit(50)
    ).all()

    executions = db.scalars(
        select(SplitExecution).where(SplitExecution.user_id == user.id)
        .order_by(SplitExecution.created_at.desc(), SplitExecution.id.desc())
        .limit(100)
    ).all()
    execution_items = []
    for execution in executions:
        allocations = db.scalars(
            select(SplitAllocation)
            .where(SplitAllocation.split_execution_id == execution.id)
            .order_by(SplitAllocation.priority_snapshot, SplitAllocation.id)
        ).all()
        execution_items.append({
            "id": execution.id,
            "salary_account_id": execution.salary_account_id,
            "salary_receipt_transaction_id": execution.salary_receipt_transaction_id,
            "execution_type": _enum_value(execution.execution_type),
            "status": _enum_value(execution.status),
            "currency_code": execution.currency_code,
            "original_salary_minor": execution.original_salary_minor,
            "available_minor": execution.available_minor,
            "allocated_minor": execution.allocated_minor,
            "remaining_minor": execution.remaining_minor,
            "initiated_at": execution.initiated_at.isoformat(),
            "completed_at": execution.completed_at.isoformat() if execution.completed_at else None,
            "allocations": [{
                "rule_name": item.rule_name_snapshot,
                "allocation_type": item.allocation_type_snapshot,
                "allocation_value": str(item.allocation_value_snapshot),
                "priority": item.priority_snapshot,
                "destination_type": item.destination_type,
                "destination_name": item.destination_name_snapshot,
                "requested_minor": item.requested_minor,
                "allocated_minor": item.allocated_minor,
                "status": _enum_value(item.status),
                "skip_reason": item.skip_reason,
            } for item in allocations],
        })

    eligible, reason = _customer_eligibility(
        user,
        verification,
        next((item for item in accounts if item.status == SalaryAccountStatus.ACTIVE), None),
    )
    detail = {
        "customer": {
            "id": user.id,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "phone_number": user.phone_number,
            "country_code": user.country_code,
            "is_active": user.is_active,
            "is_email_verified": user.is_email_verified,
            "profile_completed_at": user.profile_completed_at.isoformat() if user.profile_completed_at else None,
            "created_at": user.created_at.isoformat(),
            "updated_at": user.updated_at.isoformat(),
            "salary_account_eligible": eligible,
            "salary_account_ineligibility_reason": reason,
        },
        "verification": {
            "status": _enum_value(verification.status) if verification else "not_started",
            "provider": verification.provider_name if verification else None,
            "identity_type": _enum_value(verification.identity_type) if verification else None,
            "liveness_required": verification.liveness_required if verification else False,
            "liveness_status": _enum_value(verification.liveness_status) if verification else "not_started",
            "failure_reason_code": verification.failure_reason_code if verification else None,
            "submitted_at": verification.submitted_at.isoformat() if verification and verification.submitted_at else None,
            "decision_at": verification.decision_at.isoformat() if verification and verification.decision_at else None,
        },
        "salary_transactions": [
            _salary_transaction_item(db, transaction)
            for transaction in salary_transactions
        ],
        "salary_accounts": [{
            "id": item.id,
            "provider": item.provider_name,
            "bank_name": item.bank_name,
            "account_name": item.account_name,
            "account_number_masked": (
                f"****{item.account_number_last4}" if item.account_number_last4 else None
            ),
            "currency_code": item.currency_code,
            "status": _enum_value(item.status),
            "provisioned_at": item.provisioned_at.isoformat() if item.provisioned_at else None,
            "closed_at": item.closed_at.isoformat() if item.closed_at else None,
        } for item in accounts],
        "wallets": [{
            "id": item.id,
            "name": item.name,
            "category": _enum_value(item.category),
            "description": item.description,
            "target_amount": str(item.target_amount) if item.target_amount is not None else None,
            "currency_code": item.currency_code,
            "archived_at": item.archived_at.isoformat() if item.archived_at else None,
            "created_at": item.created_at.isoformat(),
        } for item in wallets],
        "beneficiaries": [{
            "id": item.id,
            "name": item.name,
            "category": _enum_value(item.category),
            "bank_name": item.bank_name,
            "bank_code": item.bank_code,
            "account_name": item.account_name,
            "account_number_masked": f"****{item.account_number_last4}",
            "account_validation_status": item.account_validation_status,
            "provider_recipient_status": item.provider_recipient_status,
            "archived_at": item.archived_at.isoformat() if item.archived_at else None,
            "created_at": item.created_at.isoformat(),
        } for item in beneficiaries],
        "split_rules": rule_items,
        "split_executions": execution_items,
    }
    # Support read-only is intentionally limited to identity/profile support.
    # Financial destinations and salary history require an operational,
    # compliance or finance role.
    if admin.role == "support_read_only":
        detail["salary_transactions"] = []
        detail["salary_accounts"] = []
        detail["wallets"] = []
        detail["beneficiaries"] = []
        detail["split_rules"] = []
        detail["split_executions"] = []

    _audit_read(
        db, admin=admin, request=request,
        action="admin.customers.detail.read",
        resource="customer_detail", result_count=1, target_id=user.id,
    )
    return detail


@router.get(
    "/customers/{user_id}/split-executions",
    response_model=AdminSplitExecutionPage,
)
def list_admin_customer_split_executions(
    user_id: int,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    admin=Depends(require_admin_roles(*FINANCIAL_READ_ROLES)),
    db: Session = Depends(get_db),
):
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=404, detail="Customer not found.")

    statement = select(SplitExecution).where(SplitExecution.user_id == user_id)
    total = int(db.scalar(
        select(func.count()).select_from(statement.subquery())
    ) or 0)
    executions = db.scalars(
        statement.order_by(
            SplitExecution.created_at.desc(),
            SplitExecution.id.desc(),
        ).offset(offset).limit(limit)
    ).all()

    items = []
    for execution in executions:
        allocations = db.scalars(
            select(SplitAllocation)
            .where(SplitAllocation.split_execution_id == execution.id)
            .order_by(SplitAllocation.priority_snapshot, SplitAllocation.id)
        ).all()
        items.append({
            "id": execution.id,
            "salary_account_id": execution.salary_account_id,
            "salary_receipt_transaction_id": execution.salary_receipt_transaction_id,
            "execution_type": _enum_value(execution.execution_type),
            "status": _enum_value(execution.status),
            "currency_code": execution.currency_code,
            "original_salary_minor": execution.original_salary_minor,
            "available_minor": execution.available_minor,
            "allocated_minor": execution.allocated_minor,
            "remaining_minor": execution.remaining_minor,
            "initiated_at": execution.initiated_at.isoformat(),
            "completed_at": execution.completed_at.isoformat() if execution.completed_at else None,
            "allocations": [{
                "rule_name": allocation.rule_name_snapshot,
                "allocation_type": allocation.allocation_type_snapshot,
                "allocation_value": str(allocation.allocation_value_snapshot),
                "priority": allocation.priority_snapshot,
                "destination_type": allocation.destination_type,
                "destination_name": allocation.destination_name_snapshot,
                "requested_minor": allocation.requested_minor,
                "available_minor": allocation.available_minor,
                "allocated_minor": allocation.allocated_minor,
                "status": _enum_value(allocation.status),
                "skip_reason": allocation.skip_reason,
            } for allocation in allocations],
        })

    _audit_read(
        db, admin=admin, request=request,
        action="admin.customers.split_executions.read",
        resource="customer_split_execution_history",
        result_count=len(items), target_id=user_id,
    )
    return AdminSplitExecutionPage(
        items=items,
        limit=limit,
        offset=offset,
        total=total,
    )


@router.get(
    "/salary-transactions",
    response_model=AdminSalaryTransactionPage,
)
def list_admin_salary_transactions(
    request: Request,
    user_id: int | None = Query(default=None, ge=1),
    transaction_status: str | None = Query(default=None, alias="status", max_length=20),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    admin=Depends(require_admin_roles(*FINANCIAL_READ_ROLES)),
    db: Session = Depends(get_db),
):
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="from_date must not be later than to_date.")
    statement = select(JournalTransaction).where(
        JournalTransaction.transaction_type == JournalTransactionType.SALARY_RECEIPT
    )
    if user_id is not None:
        statement = statement.where(JournalTransaction.user_id == user_id)
    if transaction_status is not None:
        try:
            selected_status = JournalTransactionStatus(transaction_status)
        except ValueError:
            raise HTTPException(status_code=422, detail="Unsupported transaction status filter.")
        statement = statement.where(JournalTransaction.status == selected_status)
    if from_date is not None:
        statement = statement.where(JournalTransaction.created_at >= from_date)
    if to_date is not None:
        statement = statement.where(JournalTransaction.created_at <= to_date)

    total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    rows = db.scalars(
        statement.order_by(JournalTransaction.created_at.desc(), JournalTransaction.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    _audit_read(
        db, admin=admin, request=request,
        action="admin.salary_transactions.list.read",
        resource="salary_transactions", result_count=len(rows),
    )
    return AdminSalaryTransactionPage(
        items=[_salary_transaction_item(db, row) for row in rows],
        limit=limit,
        offset=offset,
        total=total,
    )


@router.get(
    "/salary-transactions/{transaction_id}",
    response_model=AdminSalaryTransactionDetail,
)
def get_admin_salary_transaction(
    transaction_id: int,
    request: Request,
    admin=Depends(require_admin_roles(*FINANCIAL_READ_ROLES)),
    db: Session = Depends(get_db),
):
    transaction = db.get(JournalTransaction, transaction_id)
    if (
        transaction is None
        or transaction.transaction_type != JournalTransactionType.SALARY_RECEIPT
    ):
        raise HTTPException(status_code=404, detail="Salary transaction not found.")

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
            LedgerAccount.user_id == transaction.user_id,
        )
        .order_by(LedgerEntry.line_number)
    ).all()
    execution = db.scalar(
        select(SplitExecution)
        .where(SplitExecution.salary_receipt_transaction_id == transaction.id)
        .order_by(SplitExecution.created_at.desc(), SplitExecution.id.desc())
        .limit(1)
    )
    execution_detail = None
    if execution is not None:
        allocations = db.scalars(
            select(SplitAllocation)
            .where(SplitAllocation.split_execution_id == execution.id)
            .order_by(SplitAllocation.priority_snapshot, SplitAllocation.id)
        ).all()
        execution_detail = {
            "id": execution.id,
            "execution_type": _enum_value(execution.execution_type),
            "status": _enum_value(execution.status),
            "currency_code": execution.currency_code,
            "original_salary_minor": execution.original_salary_minor,
            "available_minor": execution.available_minor,
            "allocated_minor": execution.allocated_minor,
            "remaining_minor": execution.remaining_minor,
            "initiated_at": execution.initiated_at.isoformat(),
            "completed_at": execution.completed_at.isoformat() if execution.completed_at else None,
            "allocations": [{
                "rule_name": item.rule_name_snapshot,
                "allocation_type": item.allocation_type_snapshot,
                "allocation_value": str(item.allocation_value_snapshot),
                "priority": item.priority_snapshot,
                "destination_type": item.destination_type,
                "destination_name": item.destination_name_snapshot,
                "requested_minor": item.requested_minor,
                "allocated_minor": item.allocated_minor,
                "status": _enum_value(item.status),
                "skip_reason": item.skip_reason,
            } for item in allocations],
        }
    result = _salary_transaction_item(db, transaction)
    result["description"] = transaction.description
    result["entries"] = [{
        "line_number": row.line_number,
        "direction": _enum_value(row.direction),
        "amount_minor": row.amount_minor,
        "currency_code": row.currency_code,
        "account_type": _enum_value(row.account_type),
    } for row in entries]
    result["split_execution"] = execution_detail
    _audit_read(
        db, admin=admin, request=request,
        action="admin.salary_transactions.detail.read",
        resource="salary_transaction_detail", result_count=1,
        target_id=transaction.user_id,
    )
    return result
