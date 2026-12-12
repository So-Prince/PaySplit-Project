"""Monnify disbursement webhook intake.

Notifications only trigger an authenticated read-only status lookup. The
worker never trusts status/amount fields from the webhook for ledger changes.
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
from app.models.payout import OutboxEvent, OutboxEventStatus, PayoutProviderEvent

router = APIRouter(prefix="/webhooks/payouts", tags=["Payout Webhooks"])
MAX_WEBHOOK_BYTES = 64 * 1024
SUPPORTED_EVENTS = {
    "SUCCESSFUL_DISBURSEMENT",
    "FAILED_DISBURSEMENT",
    "REVERSED_DISBURSEMENT",
}


def _signature_is_valid(raw_body: bytes, signature: str | None) -> bool:
    if not signature:
        return settings.monnify_env == "sandbox"
    secret = settings.monnify_secret_key.get_secret_value() if settings.monnify_secret_key else ""
    if not secret:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    supplied = signature.strip().lower()
    if supplied.startswith("sha512="):
        supplied = supplied[7:]
    return hmac.compare_digest(expected, supplied)


@router.post("/monnify", status_code=status.HTTP_200_OK)
async def receive_monnify_disbursement_webhook(
    request: Request,
    monnify_signature: str | None = Header(default=None, alias="monnify-signature"),
    db: Session = Depends(get_db),
):
    if settings.payout_provider != "monnify":
        raise HTTPException(status_code=404, detail="Monnify payout webhooks are not enabled.")
    raw_body = await request.body()
    if len(raw_body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Webhook payload is too large.")
    if not _signature_is_valid(raw_body, monnify_signature):
        raise HTTPException(status_code=401, detail="Monnify webhook signature is invalid.")
    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=422, detail="Invalid Monnify webhook JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Invalid Monnify webhook payload.")
    event_type = payload.get("eventType")
    data = payload.get("eventData")
    if event_type not in SUPPORTED_EVENTS or not isinstance(data, dict):
        raise HTTPException(status_code=422, detail="Unsupported Monnify disbursement event.")

    reference = data.get("reference")
    if (
        not isinstance(reference, str)
        or not reference.strip()
        or len(reference.strip()) > 100
    ):
        raise HTTPException(status_code=422, detail="Merchant transfer reference is missing or too long.")
    provider_transaction_reference = data.get("transactionReference")
    provider_transaction_reference = (
        provider_transaction_reference.strip()
        if isinstance(provider_transaction_reference, str) else ""
    )
    if len(provider_transaction_reference) > 150:
        raise HTTPException(status_code=422, detail="Monnify transaction reference is too long.")
    provider_status = str(data.get("status") or "").strip().upper()

    event_identity = "|".join(
        ("monnify", event_type, reference.strip(), provider_transaction_reference, provider_status)
    )
    event_id = hashlib.sha256(event_identity.encode("utf-8")).hexdigest()
    existing = db.scalar(
        select(PayoutProviderEvent).where(
            PayoutProviderEvent.provider == "monnify",
            PayoutProviderEvent.provider_event_id == event_id,
        )
    )
    if existing is not None:
        return {"received": True, "duplicate": True}

    db.add(PayoutProviderEvent(
        provider="monnify",
        provider_event_id=event_id,
        event_type=event_type,
        transfer_reference=reference.strip(),
        payload_sha256=hashlib.sha256(raw_body).hexdigest(),
        processing_status="received",
    ))
    db.add(OutboxEvent(
        event_type="monnify.payout.provider_event_received",
        aggregate_type="payout_transfer",
        aggregate_id=reference.strip(),
        deduplication_key=f"monnify:payout:webhook:{event_id}",
        payload={
            "provider": "monnify",
            "event_id": event_id,
            "event_type": event_type,
            "reference": reference.strip(),
            "provider_transaction_reference": provider_transaction_reference or None,
        },
        status=OutboxEventStatus.PENDING,
        attempts=0,
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        duplicate = db.scalar(
            select(PayoutProviderEvent).where(
                PayoutProviderEvent.provider == "monnify",
                PayoutProviderEvent.provider_event_id == event_id,
            )
        )
        if duplicate is not None:
            return {"received": True, "duplicate": True}
        raise
    return {
        "received": True,
        "queued": True,
        "message": "Monnify transfer status queued for server-side verification.",
    }
