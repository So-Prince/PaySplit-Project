"""Paystack DVA assignment webhook and secure account activation."""
import hashlib
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.salary_provisioning import (
    SalaryProvisioningEvent,
    SalaryProvisioningEventStatus,
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from app.services.paystack_webhooks import verify_paystack_signature
from app.services.salary_account_encryption import (
    SalaryAccountEncryptionError,
    encrypt_salary_account_number,
)

router = APIRouter(prefix="/webhooks/paystack", tags=["Paystack Webhooks"])

ASSIGNMENT_EVENTS = {
    "dedicatedaccount.assign.success",
    "dedicatedaccount.assign.failed",
}
MAX_WEBHOOK_BYTES = 64 * 1024


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _signature_is_valid(raw_body: bytes, request: Request) -> bool:
    return verify_paystack_signature(
        raw_body=raw_body,
        paystack_signature=request.headers.get("paystack-signature"),
        legacy_signature=request.headers.get("x-paystack-signature"),
        webhook_signing_secret=(
            settings.paystack_webhook_secret.get_secret_value()
            if settings.paystack_webhook_secret
            else None
        ),
        legacy_secret_key=(
            settings.paystack_secret_key.get_secret_value()
            if settings.paystack_secret_key
            else None
        ),
    )


def _customer_code(data: dict) -> str | None:
    customer = data.get("customer")
    value = customer.get("customer_code") if isinstance(customer, dict) else None
    if isinstance(value, str) and value.startswith("CUS_") and len(value) <= 150:
        return value
    return None


@router.post("/salary-account-assignment", status_code=status.HTTP_200_OK)
async def receive_salary_account_assignment_webhook(
    request: Request,
    db: Session = Depends(get_db),
):
    if settings.salary_account_provider != "paystack":
        raise HTTPException(status_code=404, detail="Paystack salary-account provider is not enabled.")

    raw_body = await request.body()
    if len(raw_body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Webhook payload is too large.")
    if not _signature_is_valid(raw_body, request):
        raise HTTPException(status_code=401, detail="Paystack webhook signature is missing or invalid.")

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=422, detail="Invalid webhook JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Invalid webhook payload.")

    event_type = payload.get("event")
    data = payload.get("data")
    if (
        not isinstance(event_type, str)
        or event_type not in ASSIGNMENT_EVENTS
        or not isinstance(data, dict)
    ):
        raise HTTPException(status_code=422, detail="Unsupported Paystack assignment event.")

    customer_code = _customer_code(data)
    if customer_code is None:
        raise HTTPException(status_code=422, detail="Paystack customer reference is missing.")

    event_reference = hashlib.sha256(
        f"{event_type}|{customer_code}".encode("utf-8")
    ).hexdigest()
    existing_event = db.scalar(
        select(SalaryProvisioningEvent).where(
            SalaryProvisioningEvent.provider_name == "paystack",
            SalaryProvisioningEvent.event_reference == event_reference,
        )
    )
    if existing_event is not None:
        return {
            "accepted": True,
            "duplicate_event": True,
            "processing_status": existing_event.processing_status.value,
        }

    provisioning = db.scalar(
        select(SalaryProvisioningRequest)
        .where(
            SalaryProvisioningRequest.provider_name == "paystack",
            SalaryProvisioningRequest.provider_request_reference == customer_code,
        )
        .with_for_update()
    )
    if provisioning is None:
        raise HTTPException(
            status_code=409,
            detail="Paystack customer is not linked to a local provisioning request.",
        )

    if provisioning.status != SalaryProvisioningStatus.PENDING:
        raise HTTPException(status_code=409, detail="Provisioning request is not pending.")

    event_record = SalaryProvisioningEvent(
        provisioning_request_id=provisioning.id,
        provider_name="paystack",
        event_reference=event_reference,
        event_type=event_type,
        processing_status=SalaryProvisioningEventStatus.RECEIVED,
        is_simulated=False,
    )
    db.add(event_record)

    if event_type == "dedicatedaccount.assign.failed":
        provisioning.status = SalaryProvisioningStatus.FAILED
        provisioning.failure_code = "paystack_dva_assignment_failed"
        provisioning.failure_message = "Paystack could not assign a dedicated salary account."
        provisioning.requires_reconciliation = False
        provisioning.completed_at = utc_now()
        event_record.processing_status = SalaryProvisioningEventStatus.PROCESSED
        event_record.processed_at = utc_now()
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            duplicate = db.scalar(
                select(SalaryProvisioningEvent).where(
                    SalaryProvisioningEvent.provider_name == "paystack",
                    SalaryProvisioningEvent.event_reference == event_reference,
                )
            )
            if duplicate is not None:
                return {"accepted": True, "duplicate_event": True}
            raise
        return {"accepted": True, "duplicate_event": False, "account_activated": False}

    dedicated = data.get("dedicated_account")
    bank = dedicated.get("bank") if isinstance(dedicated, dict) else None
    account_number = dedicated.get("account_number") if isinstance(dedicated, dict) else None
    account_name = dedicated.get("account_name") if isinstance(dedicated, dict) else None
    bank_name = bank.get("name") if isinstance(bank, dict) else None
    account_id = dedicated.get("id") if isinstance(dedicated, dict) else None
    currency = dedicated.get("currency") if isinstance(dedicated, dict) else None

    if (
        not isinstance(dedicated, dict)
        or dedicated.get("assigned") is not True
        or dedicated.get("active") is not True
        or currency != "NGN"
        or not isinstance(account_number, str)
        or len(account_number) != 10
        or not account_number.isdigit()
        or not isinstance(account_name, str)
        or not account_name.strip()
        or len(account_name) > 150
        or not isinstance(bank_name, str)
        or not bank_name.strip()
        or len(bank_name) > 150
        or isinstance(account_id, bool)
        or not isinstance(account_id, (str, int))
        or not str(account_id).strip()
        or len(str(account_id)) > 150
    ):
        raise HTTPException(
            status_code=422,
            detail="Paystack assignment success payload is incomplete or invalid.",
        )

    if not provisioning.requires_reconciliation:
        raise HTTPException(
            status_code=409,
            detail="No confirmed DVA assignment request is awaiting reconciliation.",
        )

    try:
        encrypted_account_number = encrypt_salary_account_number(account_number)
    except SalaryAccountEncryptionError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Salary-account encryption is not configured correctly.",
        )

    existing_account = db.scalar(
        select(SalaryAccount)
        .where(SalaryAccount.user_id == provisioning.user_id)
        .with_for_update()
    )
    if existing_account is not None and existing_account.status == SalaryAccountStatus.ACTIVE:
        raise HTTPException(status_code=409, detail="An active salary account already exists.")

    now = utc_now()
    if existing_account is None:
        salary_account = SalaryAccount(
            user_id=provisioning.user_id,
            provider_name="paystack",
            provider_account_reference=str(account_id)[:150],
            bank_name=bank_name.strip(),
            account_name=account_name.strip(),
            account_number_encrypted=encrypted_account_number,
            account_number_last4=account_number[-4:],
            currency_code="NGN",
            status=SalaryAccountStatus.ACTIVE,
            provisioned_at=now,
        )
        db.add(salary_account)
    else:
        existing_account.provider_name = "paystack"
        existing_account.provider_account_reference = str(account_id)[:150]
        existing_account.bank_name = bank_name.strip()
        existing_account.account_name = account_name.strip()
        existing_account.account_number_encrypted = encrypted_account_number
        existing_account.account_number_last4 = account_number[-4:]
        existing_account.currency_code = "NGN"
        existing_account.status = SalaryAccountStatus.ACTIVE
        existing_account.failure_reason = None
        existing_account.provisioned_at = now
        existing_account.closed_at = None

    provisioning.status = SalaryProvisioningStatus.SUCCEEDED
    provisioning.requires_reconciliation = False
    provisioning.failure_code = None
    provisioning.failure_message = None
    provisioning.completed_at = now
    event_record.processing_status = SalaryProvisioningEventStatus.PROCESSED
    event_record.processed_at = now

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        duplicate = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "paystack",
                SalaryProvisioningEvent.event_reference == event_reference,
            )
        )
        if duplicate is not None:
            return {"accepted": True, "duplicate_event": True}
        raise HTTPException(status_code=409, detail="Salary-account assignment conflicts with an existing account.")

    return {
        "accepted": True,
        "duplicate_event": False,
        "account_activated": True,
        "account_last4": account_number[-4:],
        "currency_code": "NGN",
    }
