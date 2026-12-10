"""Authenticated Paystack customer-identification webhook intake.

This endpoint records minimal event metadata only. It deliberately does not
assign a DVA or persist the raw webhook payload; asynchronous processing must
perform those provider calls after the event has been durably recorded.
"""
import hashlib
import hmac
import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.salary_provisioning import (
    SalaryProvisioningEvent,
    SalaryProvisioningEventStatus,
    SalaryProvisioningRequest,
)

router = APIRouter(prefix="/webhooks/paystack", tags=["Paystack Webhooks"])

IDENTIFICATION_EVENTS = {
    "customeridentification.success",
    "customeridentification.failed",
}
MAX_WEBHOOK_BYTES = 64 * 1024


def _webhook_secret() -> str | None:
    secret = settings.paystack_webhook_secret or settings.paystack_secret_key
    if secret is None:
        return None
    value = secret.get_secret_value()
    return value if value else None


def _valid_signature(raw_body: bytes, signature: str | None) -> bool:
    secret = _webhook_secret()
    if not secret or not signature:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha512,
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def _customer_code(data: dict) -> str | None:
    customer = data.get("customer")
    candidates = (
        data.get("customer_code"),
        customer.get("customer_code") if isinstance(customer, dict) else None,
    )
    for value in candidates:
        if isinstance(value, str) and value.startswith("CUS_") and len(value) <= 150:
            return value
    return None


@router.post("/salary-account-identification", status_code=status.HTTP_200_OK)
async def receive_salary_account_identification_webhook(
    request: Request,
    x_paystack_signature: str | None = Header(
        default=None,
        alias="x-paystack-signature",
    ),
    db: Session = Depends(get_db),
):
    """Verify and persist Paystack's asynchronous customer-identification event."""
    if settings.salary_account_provider != "paystack":
        raise HTTPException(status_code=404, detail="Paystack salary-account provider is not enabled.")

    raw_body = await request.body()
    if len(raw_body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Webhook payload is too large.")

    if not _valid_signature(raw_body, x_paystack_signature):
        raise HTTPException(
            status_code=401,
            detail="Paystack webhook signature is missing or invalid.",
        )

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
        or event_type not in IDENTIFICATION_EVENTS
        or not isinstance(data, dict)
    ):
        raise HTTPException(status_code=422, detail="Unsupported Paystack event.")

    customer_code = _customer_code(data)
    if customer_code is None:
        raise HTTPException(
            status_code=422,
            detail="Paystack event does not contain a valid customer reference.",
        )

    # Paystack does not provide a stable event ID in every webhook payload.
    # A body digest provides deterministic duplicate detection without storing
    # the raw payload or any BVN/bank-account details.
    event_reference = hashlib.sha256(raw_body).hexdigest()
    provisioning_request = db.scalar(
        select(SalaryProvisioningRequest).where(
            SalaryProvisioningRequest.provider_name == "paystack",
            SalaryProvisioningRequest.provider_request_reference == customer_code,
        )
    )

    event_record = SalaryProvisioningEvent(
        provisioning_request_id=(
            provisioning_request.id if provisioning_request is not None else None
        ),
        provider_name="paystack",
        event_reference=event_reference,
        event_type=event_type,
        processing_status=SalaryProvisioningEventStatus.RECEIVED,
        is_simulated=False,
        processing_error=(
            None
            if provisioning_request is not None
            else "Awaiting reconciliation to a provisioning request."
        ),
    )
    db.add(event_record)

    try:
        db.commit()
        db.refresh(event_record)
        return {
            "accepted": True,
            "duplicate_event": False,
            "event_reference": event_reference,
            "correlated": provisioning_request is not None,
            "processing_status": event_record.processing_status.value,
            "message": (
                "Event recorded for asynchronous processing."
                if provisioning_request is not None
                else "Event recorded and awaiting provisioning reconciliation."
            ),
        }
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "paystack",
                SalaryProvisioningEvent.event_reference == event_reference,
            )
        )
        if existing is not None:
            return {
                "accepted": True,
                "duplicate_event": True,
                "event_reference": event_reference,
                "correlated": existing.provisioning_request_id is not None,
                "processing_status": existing.processing_status.value,
                "message": "Duplicate event already recorded.",
            }
        raise HTTPException(
            status_code=409,
            detail="Paystack webhook could not be recorded.",
        )
