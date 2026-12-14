"""Restricted administrative recovery operations for staging payout tests.

This module deliberately supports only recovery of an allocation that was
skipped solely because Sandbox dispatch was disabled. It cannot create a new
salary credit, change an allocation amount, or operate in production.
"""
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.destinations import Beneficiary
from app.models.journal import JournalTransaction, JournalTransactionStatus, JournalTransactionType
from app.models.ledger import LedgerAccount, LedgerAccountStatus, LedgerAccountType
from app.models.payout import PayoutTransfer
from app.models.split_execution import (
    SplitAllocation,
    SplitAllocationStatus,
    SplitExecution,
)
from app.services.admin_audit import record_admin_audit
from app.services.payout_reservations import (
    PayoutReservationError,
    reserve_beneficiary_payout,
)
from app.services.payout_worker import payout_dispatch_enabled

from app.api.v1.endpoints.admin import require_admin_roles


router = APIRouter(prefix="/admin/sandbox", tags=["Administrator Sandbox Payouts"])


class RetrySkippedAllocationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_sandbox_payout: bool


@router.post("/split-allocations/{allocation_id}/retry")
def retry_dispatch_disabled_allocation(
    allocation_id: int,
    payload: RetrySkippedAllocationRequest,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=16, max_length=128),
    admin=Depends(require_admin_roles("operations", "finance", "super_admin")),
    db: Session = Depends(get_db),
):
    """Reserve and enqueue one previously skipped, verified beneficiary allocation."""
    if settings.app_env.lower() not in {"staging", "stage"}:
        raise HTTPException(status_code=404, detail="Not found.")
    if not payout_dispatch_enabled(settings):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Monnify Sandbox dispatch is not enabled.",
        )
    if settings.payout_live_enabled or settings.payout_funding_confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Live payout and funding gates must remain disabled.",
        )
    if not payload.confirm_sandbox_payout:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Explicit Sandbox payout confirmation is required.",
        )

    allocation = db.scalar(
        select(SplitAllocation)
        .where(SplitAllocation.id == allocation_id)
        .with_for_update()
    )
    if allocation is None:
        raise HTTPException(status_code=404, detail="Allocation not found.")

    # The allocation-derived key is stable across retries and matches the
    # payout reservation service's persisted idempotency key.
    expected_idempotency_key = f"beneficiary-allocation:{allocation.id}"
    if idempotency_key != expected_idempotency_key:
        raise HTTPException(status_code=409, detail="Idempotency-Key must match this allocation recovery operation.")

    # A retry after a successful reservation returns the same payout instruction.
    existing_payout = db.scalar(
        select(PayoutTransfer).where(
            PayoutTransfer.split_allocation_id == allocation.id
        )
    )
    if existing_payout is not None:
        if (
            existing_payout.amount_minor != allocation.requested_minor
            or existing_payout.currency_code != "NGN"
            or existing_payout.provider != "monnify"
            or existing_payout.idempotency_key != expected_idempotency_key
        ):
            raise HTTPException(status_code=409, detail="Existing payout does not match this allocation.")
        return {
            "allocation_id": allocation.id,
            "payout_transfer_id": existing_payout.id,
            "transfer_reference": existing_payout.transfer_reference,
            "amount_minor": existing_payout.amount_minor,
            "currency_code": existing_payout.currency_code,
            "status": existing_payout.status.value,
            "environment": "sandbox",
            "idempotent_replay": True,
        }

    if (
        allocation.status != SplitAllocationStatus.SKIPPED
        or allocation.skip_reason != "payout_dispatch_disabled"
        or allocation.destination_type != "beneficiary"
        or allocation.requested_minor <= 0
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a positive beneficiary allocation skipped because Sandbox dispatch was disabled can be retried.",
        )

    execution = db.scalar(
        select(SplitExecution)
        .where(SplitExecution.id == allocation.split_execution_id)
        .with_for_update()
    )
    if execution is None or execution.user_id <= 0 or execution.currency_code != "NGN":
        raise HTTPException(status_code=409, detail="The source split execution is invalid.")

    receipt = db.scalar(
        select(JournalTransaction).where(
            JournalTransaction.id == execution.salary_receipt_transaction_id,
            JournalTransaction.user_id == execution.user_id,
            JournalTransaction.transaction_type == JournalTransactionType.SALARY_RECEIPT,
            JournalTransaction.status == JournalTransactionStatus.POSTED,
            JournalTransaction.currency_code == "NGN",
        )
    )
    if receipt is None:
        raise HTTPException(status_code=409, detail="A posted NGN salary receipt is required.")

    beneficiary = db.scalar(
        select(Beneficiary)
        .where(
            Beneficiary.id == allocation.destination_id_snapshot,
            Beneficiary.user_id == execution.user_id,
        )
        .with_for_update()
    )
    if beneficiary is None or beneficiary.archived_at is not None:
        raise HTTPException(status_code=409, detail="The beneficiary is unavailable.")
    if (
        beneficiary.payout_provider != "monnify"
        or beneficiary.account_validation_status != "verified"
        or beneficiary.account_verified_at is None
        or beneficiary.provider_recipient_status != "not_required"
        or beneficiary.provider_recipient_code is not None
        or not beneficiary.bank_code
        or not beneficiary.account_name
    ):
        raise HTTPException(status_code=409, detail="The beneficiary must pass current Monnify verification checks.")

    salary_ledger = db.scalar(
        select(LedgerAccount)
        .where(
            LedgerAccount.salary_account_id == execution.salary_account_id,
            LedgerAccount.user_id == execution.user_id,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_SALARY,
            LedgerAccount.status == LedgerAccountStatus.ACTIVE,
        )
        .with_for_update()
    )
    if salary_ledger is None or salary_ledger.currency_code != "NGN":
        raise HTTPException(status_code=409, detail="The source Salary Account ledger is unavailable.")

    try:
        payout = reserve_beneficiary_payout(
            db,
            execution=execution,
            allocation=allocation,
            beneficiary=beneficiary,
            salary_ledger=salary_ledger,
        )
        record_admin_audit(
            db,
            admin_id=admin.id,
            action="admin.sandbox.skipped_allocation.retry",
            purpose_code="sandbox_payout_recovery",
            outcome="success",
            target_type="split_allocation",
            target_id=str(allocation.id),
            request_id=request.headers.get("x-request-id"),
            metadata={
                "role": admin.role,
                "amount_minor": allocation.requested_minor,
                "currency_code": "NGN",
                "external_payout_dispatch": True,
            },
        )
        db.commit()
        db.refresh(payout)
    except PayoutReservationError as exc:
        db.rollback()
        record_admin_audit(
            db,
            admin_id=admin.id,
            action="admin.sandbox.skipped_allocation.retry",
            purpose_code="sandbox_payout_recovery",
            outcome="denied",
            target_type="split_allocation",
            target_id=str(allocation_id),
            request_id=request.headers.get("x-request-id"),
            metadata={"role": admin.role},
        )
        db.commit()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise

    return {
        "allocation_id": allocation.id,
        "payout_transfer_id": payout.id,
        "transfer_reference": payout.transfer_reference,
        "amount_minor": payout.amount_minor,
        "currency_code": payout.currency_code,
        "status": payout.status.value,
        "environment": "sandbox",
        "idempotent_replay": False,
    }
