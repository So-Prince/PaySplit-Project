"""Monnify Sandbox webhook intake.

Webhook notifications are triggers only. This endpoint stores a minimal,
deduplicated outbox event. It never credits salary or posts ledger entries;
a separate worker must verify the transaction with Monnify's API first.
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
from app.models.payout import OutboxEvent, OutboxEventStatus

router = APIRouter(prefix="/webhooks/payments", tags=["Payment Webhooks"])
MAX_WEBHOOK_BYTES = 64 * 1024
SUPPORTED_EVENTS = {"SUCCESSFUL_TRANSACTION"}


def _signature_state(raw_body: bytes, signature: str | None) -> tuple[bool, bool]:
    # Monnify Sandbox omits this header. Accept the notification as a trigger,
    # but never treat an unsigned Sandbox payload as authenticated evidence.
    if not signature:
        return settings.monnify_env == "sandbox", False
    secret = (
        settings.monnify_secret_key.get_secret_value()
        if settings.monnify_secret_key else ""
    )
    if not secret:
        return False, False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    supplied = signature.strip().lower()
    if supplied.startswith("sha512="):
        supplied = supplied[7:]
    valid = hmac.compare_digest(expected, supplied)
    return valid, valid


def _valid_signature(raw_body: bytes, signature: str | None) -> bool:
    """Backward-compatible boolean helper for focused signature tests."""
    return _signature_state(raw_body, signature)[0]


@router.post("/{provider_name}", status_code=status.HTTP_200_OK)
async def receive_payment_webhook(
    provider_name: str,
    request: Request,
    monnify_signature: str | None = Header(default=None, alias="monnify-signature"),
    db: Session = Depends(get_db),
):
    if (
        settings.payment_webhook_provider != "monnify"
        or provider_name != "monnify"
    ):
        raise HTTPException(status_code=404, detail="Webhook provider not found.")

    raw_body = await request.body()
    if len(raw_body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Webhook payload is too large.")
    signature_valid, signature_verified = _signature_state(raw_body, monnify_signature)
    if not signature_valid:
        raise HTTPException(status_code=401, detail="Monnify webhook signature is invalid.")

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=422, detail="Invalid webhook JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Invalid webhook payload.")

    event_type = payload.get("eventType") or payload.get("event")
    event_data = payload.get("eventData")
    if not isinstance(event_type, str) or event_type not in SUPPORTED_EVENTS or not isinstance(event_data, dict):
        raise HTTPException(status_code=422, detail="Unsupported Monnify webhook event.")

    transaction_reference = event_data.get("transactionReference")
    payment_reference = event_data.get("paymentReference")
    if event_type == "SUCCESSFUL_TRANSACTION":
        if (
            not isinstance(transaction_reference, str)
            or not transaction_reference.strip()
            or len(transaction_reference.strip()) > 100
        ):
            raise HTTPException(status_code=422, detail="Monnify transaction reference is missing or too long.")
        product = event_data.get("product")
        account_reference = product.get("reference") if isinstance(product, dict) else None
        product_type = product.get("type") if isinstance(product, dict) else None
        if (
            product_type != "RESERVED_ACCOUNT"
            or not isinstance(account_reference, str)
            or not account_reference.strip()
            or len(account_reference.strip()) > 150
        ):
            raise HTTPException(status_code=422, detail="Webhook is not linked to a valid reserved salary account.")
        account_reference = account_reference.strip()
        if isinstance(payment_reference, str) and len(payment_reference.strip()) > 150:
            raise HTTPException(status_code=422, detail="Monnify payment reference is too long.")
    else:
        if not isinstance(transaction_reference, str) or not transaction_reference.strip():
            raise HTTPException(status_code=422, detail="Monnify disbursement reference is missing.")
        account_reference = None

    identity = f"monnify|{event_type}|{transaction_reference}"
    event_reference = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    deduplication_key = f"monnify:webhook:{event_reference}"
    existing = db.scalar(
        select(OutboxEvent).where(OutboxEvent.deduplication_key == deduplication_key)
    )
    if existing is not None:
        return {
            "accepted": True,
            "duplicate_event": True,
            "verification_queued": existing.status in {
                OutboxEventStatus.PENDING,
                OutboxEventStatus.PROCESSING,
            },
        }

    # Do not persist raw payloads, customer details, account numbers or
    # unverified monetary amounts from a webhook. The signature flag records
    # whether the account-reference association was authenticated.
    db.add(OutboxEvent(
        event_type=f"monnify.{event_type.lower()}",
        aggregate_type="monnify_transaction",
        aggregate_id=transaction_reference.strip(),
        deduplication_key=deduplication_key,
        payload={
            "provider": "monnify",
            "event_type": event_type,
            "event_reference": event_reference,
            "transaction_reference": transaction_reference.strip(),
            "payment_reference": payment_reference if isinstance(payment_reference, str) else None,
            "account_reference": account_reference,
            "signature_verified": signature_verified,
        },
        status=OutboxEventStatus.PENDING,
        attempts=0,
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(OutboxEvent).where(OutboxEvent.deduplication_key == deduplication_key)
        )
        if existing is None:
            raise HTTPException(status_code=409, detail="Conflicting Monnify webhook event.")
        return {"accepted": True, "duplicate_event": True, "verification_queued": True}

    return {
        "accepted": True,
        "duplicate_event": False,
        "verification_queued": True,
        "message": "Monnify event queued for server-side verification; no ledger posting occurred.",
    }
