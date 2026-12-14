from datetime import date

from sqlalchemy import func, select
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    status,
)
from sqlalchemy.orm import Session
from fastapi.responses import StreamingResponse

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import LedgerAccount, LedgerAccountType
from app.models.salary_account import SalaryAccount
from app.services.statements import create_account_statement_pdf
from app.schemas.salary_account import (
    SalaryAccountResponse,
    SalaryAccountFinancialSummaryResponse,
    SalaryReceiptListItem,
    SalaryProvisioningRequestResponse,
    SalarySettingsResponse,
    SalarySettingsUpdateRequest,
    MonnifyDvaIdentityRequest,
)
from app.services.salary_accounts import (
    get_current_salary_account,
    get_salary_settings,
    salary_account_response_data,
    salary_settings_response_data,
    update_salary_settings,
    clear_salary_settings,
)
from app.services.financial_visibility import (
    get_salary_account_financial_summary,
)
from app.services.product_analytics import record_product_event
from app.services.salary_provisioning import (
    create_salary_provisioning_request,
    get_provisioning_request,
    reconcile_monnify_salary_provisioning_request,
)


router = APIRouter(
    prefix="/salary-account",
    tags=["Salary Account"],
)


def require_configuration_access(user: User) -> None:
    """
    Allow salary preference configuration before KYC,
    but require an active account and verified email.
    """

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is inactive.",
        )

    if not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verify your email before managing salary settings.",
        )


def provisioning_request_response_data(
    request_record,
) -> dict:
    if request_record.requires_reconciliation:
        message = (
            "The provider outcome has not been confirmed. "
            "Your request requires reconciliation. "
            "Do not submit another provisioning request."
        )

    elif request_record.status.value == "pending":
        message = (
            "Your salary-account provisioning request is pending. "
            "Do not assume that an account has been issued."
        )

    elif request_record.status.value == "succeeded":
        message = "The provisioning request succeeded."

    else:
        message = (
            "Salary-account provisioning failed. "
            "Please follow the next step provided by support."
        )

    return {
        "id": request_record.id,
        "status": request_record.status.value,
        "provider_name": request_record.provider_name,
        "provider_request_reference": (
            request_record.provider_request_reference
        ),
        "failure_code": request_record.failure_code,
        "failure_message": request_record.failure_message,
        "requires_reconciliation": (
            request_record.requires_reconciliation
        ),
        "is_simulated": request_record.is_simulated,
        "requested_at": request_record.requested_at,
        "completed_at": request_record.completed_at,
        "message": message,
    }

@router.get(
    "",
    response_model=SalaryAccountResponse,
)
def get_salary_account(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieve the authenticated user's salary-account status.

    This endpoint never returns a full account number.
    """

    account = get_current_salary_account(
        db=db,
        user_id=current_user.id,
    )

    return salary_account_response_data(account)


@router.get(
    "/financial-summary",
    response_model=SalaryAccountFinancialSummaryResponse,
)
def get_salary_account_financial_summary_endpoint(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the user's salary balance and confirmed salary receipt totals."""
    return get_salary_account_financial_summary(
        db,
        user_id=current_user.id,
    )


@router.get(
    "/receipts",
    response_model=list[SalaryReceiptListItem],
)
def list_salary_receipts(
    transaction_status: JournalTransactionStatus | None = None,
    limit: int = 30,
    offset: int = 0,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List salary receipts linked to the user's own salary ledger account."""
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="limit must be between 1 and 100 and offset cannot be negative.",
        )

    account = get_current_salary_account(db, current_user.id)
    if account is None:
        return []

    ledger_account = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.salary_account_id == account.id,
            LedgerAccount.user_id == current_user.id,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_SALARY,
        )
    )
    if ledger_account is None:
        return []

    statement = (
        select(
            JournalTransaction,
            func.coalesce(func.sum(LedgerEntry.amount_minor), 0).label(
                "amount_minor"
            ),
        )
        .join(
            LedgerEntry,
            LedgerEntry.journal_transaction_id == JournalTransaction.id,
        )
        .where(
            JournalTransaction.user_id == current_user.id,
            JournalTransaction.transaction_type
            == JournalTransactionType.SALARY_RECEIPT,
            LedgerEntry.ledger_account_id == ledger_account.id,
            LedgerEntry.direction == LedgerEntryDirection.CREDIT,
        )
        .group_by(JournalTransaction.id)
    )

    if transaction_status is not None:
        statement = statement.where(
            JournalTransaction.status == transaction_status
        )

    rows = db.execute(
        statement
        .order_by(
            JournalTransaction.created_at.desc(),
            JournalTransaction.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()

    return [
        {
            "id": transaction.id,
            "transaction_reference": transaction.transaction_reference,
            "status": transaction.status.value,
            "currency_code": transaction.currency_code,
            "amount_minor": int(amount_minor),
            "description": transaction.description,
            "created_at": transaction.created_at,
            "posted_at": transaction.posted_at,
        }
        for transaction, amount_minor in rows
    ]


@router.get(
    "/settings",
    response_model=SalarySettingsResponse,
)
def get_salary_account_settings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_configuration_access(current_user)

    settings_record = get_salary_settings(
        db=db,
        user_id=current_user.id,
    )

    return salary_settings_response_data(settings_record)


@router.put(
    "/settings",
    response_model=SalarySettingsResponse,
)
def update_salary_account_settings(
    request: SalarySettingsUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_configuration_access(current_user)

    settings_record = update_salary_settings(
        db=db,
        user_id=current_user.id,
        expected_salary_day=request.expected_salary_day,
    )

    return salary_settings_response_data(settings_record)


@router.post(
    "/provisioning-requests",
    response_model=SalaryProvisioningRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_provisioning_request(
    provisioning_details: MonnifyDvaIdentityRequest = None,
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=16,
        max_length=128,
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Request a salary collection account.

    KYC and mandatory liveness eligibility are enforced by the
    provisioning service.

    A Monnify Sandbox reserved account is verified and encrypted before activation.
    """

    request_record = create_salary_provisioning_request(
        db=db,
        user=current_user,
        idempotency_key=idempotency_key,
        consent_to_dva_identity_validation=(
            provisioning_details.consent_to_identity_validation
            if provisioning_details is not None
            else False
        ),
        identity_type=(
            provisioning_details.identity_type
            if isinstance(provisioning_details, MonnifyDvaIdentityRequest)
            else None
        ),
        identity_number=(
            provisioning_details.identity_number
            if isinstance(provisioning_details, MonnifyDvaIdentityRequest)
            else None
        ),
    )

    return provisioning_request_response_data(request_record)


@router.get(
    "/provisioning-requests/{request_id}",
    response_model=SalaryProvisioningRequestResponse,
)
def get_provisioning_request_status(
    request_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieve a provisioning request owned by the authenticated user.
    """

    request_record = get_provisioning_request(
        db=db,
        user_id=current_user.id,
        request_id=request_id,
    )

    if request_record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Provisioning request not found.",
        )

    return provisioning_request_response_data(request_record)


@router.post(
    "/provisioning-requests/{request_id}/reconcile",
    response_model=SalaryProvisioningRequestResponse,
)
def reconcile_salary_provisioning_request_endpoint(
    request_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Perform a read-only Monnify lookup for the authenticated user's
    unresolved salary-account provisioning request.

    This endpoint never creates or retries a reserved account.
    """
    request_record = get_provisioning_request(
        db=db,
        user_id=current_user.id,
        request_id=request_id,
    )

    if request_record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Provisioning request not found.",
        )

    if (
        request_record.provider_name != "monnify"
        or not request_record.requires_reconciliation
    ):
        return provisioning_request_response_data(request_record)

    try:
        reconciled = reconcile_monnify_salary_provisioning_request(
            db,
            request_id=request_id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The provisioning request could not be reconciled safely.",
        ) from exc

    return provisioning_request_response_data(reconciled)

@router.get("/statement.pdf")
def download_salary_account_statement(
    start_date: date = Query(...),
    end_date: date = Query(...),
    salary_account_id: int | None = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Download a PDF statement for one of the authenticated user's salary accounts."""
    if salary_account_id is None:
        salary_account = get_current_salary_account(db, current_user.id)
    else:
        salary_account = db.scalar(
            select(SalaryAccount).where(
                SalaryAccount.id == salary_account_id,
                SalaryAccount.user_id == current_user.id,
            )
        )
    if salary_account is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Salary account not found.",
        )

    ledger_account = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.salary_account_id == salary_account.id,
            LedgerAccount.user_id == current_user.id,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_SALARY,
        )
    )
    if ledger_account is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Salary ledger account is not initialized.",
        )

    pdf_content = create_account_statement_pdf(
        db,
        ledger_account,
        start_date=start_date,
        end_date=end_date,
    )
    filename = (
        f"paysplit-salary-statement-{start_date.isoformat()}-"
        f"{end_date.isoformat()}.pdf"
    )
    record_product_event(
        db,
        event_name="statement_delivery_attempt",
        user_id=current_user.id,
        entity_type="salary_account_statement",
        entity_id=salary_account.id,
        properties={"outcome": "success"},
    )
    db.commit()
    return StreamingResponse(
        iter([pdf_content]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete(
    "/settings",
    response_model=SalarySettingsResponse,
)
def clear_salary_account_settings(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Clear the authenticated user's expected salary day.

    This is a preference-only operation. It does not cancel, initiate,
    or modify salary collection, ledger entries, or split executions.
    """
    require_configuration_access(current_user)

    clear_salary_settings(
        db=db,
        user_id=current_user.id,
    )

    return salary_settings_response_data(None)
