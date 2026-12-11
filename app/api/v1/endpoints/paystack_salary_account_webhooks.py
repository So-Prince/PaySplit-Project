"""Authenticated Paystack customer-identification webhook intake.

This endpoint records minimal event metadata only. It deliberately does not
assign a DVA or persist the raw webhook payload; asynchronous processing must
perform those provider calls after the event has been durably recorded.
"""
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.services.paystack_webhooks import verify_paystack_signature
from app.models.payout import OutboxEvent, OutboxEventStatus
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


def _valid_signature(raw_body: bytes, request: Request) -> bool:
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
    db: Session = Depends(get_db),
):
    """Verify and persist Paystack's asynchronous customer-identification event."""
    if settings.salary_account_provider != "paystack":
        raise HTTPException(status_code=404, detail="Paystack salary-account provider is not enabled.")

    raw_body = await request.body()
    if len(raw_body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Webhook payload is too large.")

    if not _valid_signature(raw_body, request):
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
    # Use a semantic event identity so harmless JSON formatting differences
    # do not defeat deduplication. The identity contains no customer PII.
    event_identity = f"{event_type}|{customer_code}"
    event_reference = hashlib.sha256(event_identity.encode("utf-8")).hexdigest()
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
        db.flush()
        db.add(
            OutboxEvent(
                event_type="salary_account.customer_identification_received",
                aggregate_type="salary_provisioning_event",
                aggregate_id=str(event_record.id),
                deduplication_key=f"paystack:salary-account:event:{event_reference}",
                payload={
                    "provider": "paystack",
                    "event_id": event_record.id,
                    "event_type": event_type,
                    "provisioning_request_id": (
                        provisioning_request.id
                        if provisioning_request is not None
                        else None
                    ),
                    "customer_code": customer_code,
                },
                status=OutboxEventStatus.PENDING,
                attempts=0,
            )
        )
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
