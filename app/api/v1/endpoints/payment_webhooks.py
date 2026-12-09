import hashlib
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.schemas.payment_event import ProviderPaymentEventRequest
from app.services.incoming_payments import receive_and_process_payment_event


router = APIRouter(prefix="/webhooks/payments", tags=["Payment Webhooks"])


def _verify_signature(raw_body: bytes, signature: str | None) -> bool:
    configured_secret = settings.payment_webhook_secret
    if configured_secret is None or not configured_secret.get_secret_value():
        return False
    if not signature:
        return False

    supplied = signature.strip()
    if supplied.startswith("sha256="):
        supplied = supplied[7:]

    expected = hmac.new(
        configured_secret.get_secret_value().encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected, supplied)


@router.post("/{provider_name}", status_code=status.HTTP_200_OK)
async def receive_payment_webhook(
    provider_name: str,
    request: Request,
    x_paysplit_signature: str | None = Header(default=None, alias="X-PaySplit-Signature"),
    db: Session = Depends(get_db),
):
    """
    Provider-neutral HMAC webhook contract.

    This endpoint is a development/integration boundary, not a substitute
    for a selected banking provider's official signature-verification
    implementation. Only the configured provider is accepted.
    """
    if (
        settings.payment_webhook_provider == "disabled"
        or provider_name != settings.payment_webhook_provider
    ):
        raise HTTPException(status_code=404, detail="Webhook provider not found.")

    raw_body = await request.body()
    if len(raw_body) > 64 * 1024:
        raise HTTPException(status_code=413, detail="Webhook payload is too large.")

    if not _verify_signature(raw_body, x_paysplit_signature):
        raise HTTPException(
            status_code=401,
            detail="Webhook signature is missing or invalid.",
        )

    try:
        event = ProviderPaymentEventRequest.model_validate_json(raw_body)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Invalid payment event payload.")

    if event.event_type == "payment.settled" and event.settlement_status != "settled":
        raise HTTPException(
            status_code=422,
            detail="A payment.settled event must have settled status.",
        )

    try:
        record, created = receive_and_process_payment_event(
            db,
            provider_name=provider_name,
            event=event,
            raw_body=raw_body,
        )
        return {
            "accepted": True,
            "duplicate_event": not created,
            "event_reference": record.event_reference,
            "processing_status": record.processing_status.value,
            "journal_transaction_id": record.journal_transaction_id,
            "message": (
                "Payment event recorded."
                if record.processing_status.value == "posted"
                else "Payment event recorded; no salary funds were posted."
            ),
        }
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Conflicting or concurrently processed payment reference.",
        )
    except Exception:
        db.rollback()
        raise
