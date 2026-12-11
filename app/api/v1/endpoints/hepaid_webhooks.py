"""HePaid signed webhook intake.

The endpoint verifies the exact raw body, persists a minimal event record and
an outbox message, then acknowledges quickly. It never posts financial ledger
entries inside the HTTP request.
"""
import hashlib
import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.payout import (
    OutboxEvent, OutboxEventStatus, PayoutProviderEvent,
)
from app.models.salary_provisioning import (
    SalaryProvisioningEvent, SalaryProvisioningEventStatus,
)
from app.providers.hepaid_webhooks import verify_hepaid_signature

router = APIRouter(prefix="/webhooks", tags=["HePaid Webhooks"])
MAX_WEBHOOK_BYTES = 64 * 1024
TRANSFER_EVENTS = {
    "transfer.succeeded", "transfer.failed", "transfer.reversed",
}
COLLECTION_EVENTS = {"virtual_account.credited"}
ACK_ONLY_EVENTS = {
    "payment.succeeded", "payment.failed", "wallet.credited", "wallet.linked",
    "wallet.link_declined", "wallet.unlinked", "invitation.accepted",
    "invitation.completed", "invitation.declined", "invitation.expired",
    "invitation.ended", "transfer_batch.completed", "refund.succeeded",
    "refund.failed", "subscription.activated", "subscription.charged",
    "subscription.past_due", "subscription.canceled", "ping",
}


@router.post("/hepaid", status_code=200)
async def receive_hepaid_webhook(
    request: Request,
    signature: str | None = Header(default=None, alias="HePaid-Signature"),
    event_id_header: str | None = Header(default=None, alias="HePaid-Event-Id"),
    event_type_header: str | None = Header(default=None, alias="HePaid-Event-Type"),
    db: Session = Depends(get_db),
):
    secret = (
        settings.hepaid_webhook_secret.get_secret_value()
        if settings.hepaid_webhook_secret else None
    )
    api_key = (
        settings.hepaid_secret_key.get_secret_value()
        if settings.hepaid_secret_key else None
    )
    if not secret:
        raise HTTPException(status_code=404, detail="HePaid webhook is not configured.")

    raw_body = await request.body()
    if len(raw_body) > MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Webhook payload is too large.")
    if not verify_hepaid_signature(
        raw_body=raw_body, signature_header=signature, signing_secret=secret,
    ):
        raise HTTPException(status_code=401, detail="Invalid HePaid webhook signature.")

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid webhook JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload.")

    event_id = payload.get("id")
    event_type = payload.get("type")
    data = payload.get("data")
    mode = payload.get("mode")
    if (
        not isinstance(event_id, str) or not event_id or len(event_id) > 150
        or event_id_header != event_id
        or not isinstance(event_type, str)
        or event_type_header != event_type
        or not isinstance(data, dict)
        or mode not in {"Test", "Live"}
        or api_key is None
        or (mode == "Test" and not api_key.startswith("hp_test_sk_"))
        or (mode == "Live" and not api_key.startswith("hp_live_sk_"))
    ):
        raise HTTPException(status_code=400, detail="Webhook headers and event body do not match.")

    if event_type in ACK_ONLY_EVENTS:
        return {"received": True, "queued": False, "event_id": event_id}
    if event_type not in TRANSFER_EVENTS | COLLECTION_EVENTS:
        # Unknown future events are acknowledged without financial effects.
        return {"received": True, "queued": False, "event_id": event_id}

    digest = hashlib.sha256(raw_body).hexdigest()
    try:
        if event_type in TRANSFER_EVENTS:
            transfer = data.get("transfer")
            if not isinstance(transfer, dict):
                transfer = data
            reference = transfer.get("reference")
            if not isinstance(reference, str) or not reference:
                raise HTTPException(status_code=400, detail="Transfer reference is missing.")
            existing = db.scalar(select(PayoutProviderEvent).where(
                PayoutProviderEvent.provider == "hepaid",
                PayoutProviderEvent.provider_event_id == event_id,
            ))
            if existing is not None:
                return {"received": True, "duplicate": True, "event_id": event_id}
            record = PayoutProviderEvent(
                provider="hepaid", provider_event_id=event_id,
                event_type=event_type, transfer_reference=reference,
                payload_sha256=digest, processing_status="received",
            )
            db.add(record)
            db.flush()
            db.add(OutboxEvent(
                event_type="payout.provider_event_received",
                aggregate_type="payout_transfer", aggregate_id=reference,
                deduplication_key=f"hepaid:webhook:{event_id}",
                payload={"event_id": event_id, "event_type": event_type},
                status=OutboxEventStatus.PENDING, attempts=0,
            ))
        else:
            transaction = data.get("transaction")
            virtual_account = data.get("virtualAccount")
            if not isinstance(transaction, dict) or not isinstance(virtual_account, dict):
                raise HTTPException(status_code=400, detail="Virtual-account credit payload is incomplete.")
            payment_reference = transaction.get("reference")
            account_reference = virtual_account.get("reference")
            expected_amount = transaction.get("amount")
            event_amount_paid = transaction.get("amountPaid")
            event_fee_minor = transaction.get("fee")
            currency_code = transaction.get("currency")
            if (
                not isinstance(payment_reference, str) or not payment_reference
                or not isinstance(account_reference, str) or not account_reference
                or type(expected_amount) is not int or expected_amount <= 0
                or type(event_amount_paid) is not int or event_amount_paid <= 0
                or type(event_fee_minor) is not int or event_fee_minor < 0
                or not isinstance(currency_code, str) or len(currency_code) != 3
            ):
                raise HTTPException(status_code=400, detail="Payment reference, amountPaid or currency is missing or invalid.")
            existing = db.scalar(select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "hepaid",
                SalaryProvisioningEvent.event_reference == event_id,
            ))
            if existing is not None:
                return {"received": True, "duplicate": True, "event_id": event_id}
            record = SalaryProvisioningEvent(
                provisioning_request_id=None, provider_name="hepaid",
                event_reference=event_id, event_type=event_type,
                processing_status=SalaryProvisioningEventStatus.RECEIVED,
                is_simulated=False,
            )
            db.add(record)
            db.flush()
            db.add(OutboxEvent(
                event_type="hepaid.virtual_account_credit_received",
                aggregate_type="incoming_payment", aggregate_id=payment_reference,
                deduplication_key=f"hepaid:collection:{event_id}",
                payload={
                    "event_id": event_id,
                    "payment_reference": payment_reference,
                    "account_reference": account_reference,
                    "expected_amount_minor": expected_amount,
                    "event_amount_paid_minor": event_amount_paid,
                    "event_fee_minor": event_fee_minor,
                    "currency_code": currency_code.upper(),
                    "mode": mode,
                },
                status=OutboxEventStatus.PENDING, attempts=0,
            ))
        db.commit()
    except IntegrityError:
        db.rollback()
        return {"received": True, "duplicate": True, "event_id": event_id}
    return {"received": True, "queued": True, "event_id": event_id}
