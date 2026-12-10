"""Authenticated Paystack charge.success webhook intake.

The endpoint stores only a transaction reference and queues a server-side
verification. It does not trust webhook amount, customer, account, or status
fields and does not post salary funds.
"""
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.services.paystack_webhooks import verify_paystack_signature

router = APIRouter(prefix="/webhooks/paystack", tags=["Paystack Webhooks"])
CHARGE_OUTBOX_EVENT = "salary_account.paystack_charge_received"
MAX_WEBHOOK_BYTES = 64 * 1024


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


@router.post("/salary-account-charge", status_code=status.HTTP_200_OK)
async def receive_paystack_salary_account_charge_webhook(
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
    if not isinstance(payload, dict) or payload.get("event") != "charge.success":
        raise HTTPException(status_code=422, detail="Unsupported Paystack payment event.")

    data = payload.get("data")
    reference = data.get("reference") if isinstance(data, dict) else None
    if not isinstance(reference, str) or not reference.strip() or len(reference) > 100:
        raise HTTPException(status_code=422, detail="Paystack transaction reference is missing or invalid.")

    reference = reference.strip()
    event_identity = hashlib.sha256(
        f"paystack|charge.success|{reference}".encode("utf-8")
    ).hexdigest()
    deduplication_key = f"paystack:salary-account:charge:{event_identity}"

    existing = db.scalar(
        select(OutboxEvent).where(
            OutboxEvent.deduplication_key == deduplication_key
        )
    )
    if existing is not None:
        return {
            "accepted": True,
            "duplicate_event": True,
            "verification_queued": existing.status != OutboxEventStatus.FAILED,
        }

    db.add(
        OutboxEvent(
            event_type=CHARGE_OUTBOX_EVENT,
            aggregate_type="paystack_transaction",
            aggregate_id=reference,
            deduplication_key=deduplication_key,
            payload={
                "provider": "paystack",
                "event_reference": event_identity,
                "payment_reference": reference,
            },
            status=OutboxEventStatus.PENDING,
            attempts=0,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.deduplication_key == deduplication_key
            )
        )
        if existing is not None:
            return {
                "accepted": True,
                "duplicate_event": True,
                "verification_queued": existing.status != OutboxEventStatus.FAILED,
            }
        raise HTTPException(status_code=409, detail="Paystack charge event could not be queued.")

    return {
        "accepted": True,
        "duplicate_event": False,
        "verification_queued": True,
        "message": "Transaction queued for server-side verification.",
    }
