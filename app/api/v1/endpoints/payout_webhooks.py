import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.payout import (
    OutboxEvent,
    OutboxEventStatus,
    PayoutProviderEvent,
)
from app.services.paystack_webhooks import verify_paystack_signature


router = APIRouter(prefix="/webhooks", tags=["Payout Webhooks"])


@router.post("/paystack", status_code=status.HTTP_200_OK)
async def receive_paystack_webhook(
    request: Request,
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    valid = verify_paystack_signature(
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
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid Paystack webhook signature.")

    try:
        event = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid webhook payload.")

    if not isinstance(event, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload.")

    event_type = str(event.get("event") or "")
    if event_type not in {"transfer.success", "transfer.failed", "transfer.reversed"}:
        return {"received": True, "processed": False}

    data = event.get("data")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid transfer event payload.")

    reference = str(data.get("reference") or "").strip()
    if not reference:
        raise HTTPException(status_code=400, detail="Transfer reference is missing.")

    amount_value = data.get("amount")
    amount_minor = int(amount_value) if type(amount_value) is int else None
    provider_status = str(data.get("status") or "").lower()
    transfer_code = str(data.get("transfer_code") or "") or None
    currency = str(data.get("currency") or "NGN").upper()

    # Paystack does not provide a universal webhook event ID for transfer
    # events. Build a stable semantic ID so retries with harmless payload
    # formatting changes still deduplicate; retain the raw-body digest
    # separately for integrity/audit purposes.
    event_identity = "|".join(
        [event_type, reference, transfer_code or "", provider_status]
    )
    event_id = hashlib.sha256(event_identity.encode("utf-8")).hexdigest()
    payload_sha256 = hashlib.sha256(raw_body).hexdigest()
    existing = db.scalar(
        select(PayoutProviderEvent).where(
            PayoutProviderEvent.provider == "paystack",
            PayoutProviderEvent.provider_event_id == event_id,
        )
    )
    if existing is not None:
        return {"received": True, "duplicate": True}

    # Store only the fields needed for reconciliation. Never persist the
    # complete provider payload because it may contain bank/account PII.
    safe_payload = {
        "event_id": event_id,
        "event_type": event_type,
        "reference": reference,
        "transfer_code": transfer_code,
        "provider_status": provider_status,
        "amount_minor": amount_minor,
        "currency_code": currency,
    }

    db.add(
        PayoutProviderEvent(
            provider="paystack",
            provider_event_id=event_id,
            event_type=event_type,
            transfer_reference=reference,
            payload_sha256=payload_sha256,
            processing_status="received",
        )
    )
    db.add(
        OutboxEvent(
            event_type="payout.provider_event_received",
            aggregate_type="payout_transfer",
            aggregate_id=reference,
            deduplication_key=f"paystack:webhook:{event_id}",
            payload=safe_payload,
            status=OutboxEventStatus.PENDING,
            attempts=0,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        duplicate = db.scalar(
            select(PayoutProviderEvent).where(
                PayoutProviderEvent.provider == "paystack",
                PayoutProviderEvent.provider_event_id == event_id,
            )
        )
        if duplicate is not None:
            return {"received": True, "duplicate": True}
        raise

    return {"received": True, "queued": True}
