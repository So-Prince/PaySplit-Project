"""Verify Monnify collection events before salary-ledger posting."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.payment_event import PaymentEventStatus
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.providers.monnify import MonnifyClient, MonnifyError
from app.schemas.payment_event import ProviderPaymentEventRequest
from app.services.incoming_payments import receive_and_process_payment_event
from app.services.payout_outbox import claim_outbox_events, retry_outbox_event

logger = logging.getLogger("paysplit.workers.monnify_collections")
COLLECTION_EVENT_TYPE = "monnify.successful_transaction"


def _minor_units(value: object) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Monnify returned an invalid amount.") from exc
    if not amount.is_finite() or amount <= 0:
        raise ValueError("Monnify returned a non-positive amount.")
    quantized = amount.quantize(Decimal("0.01"))
    if amount != quantized:
        raise ValueError("Monnify amount has unsupported fractional kobo.")
    minor = int(quantized * 100)
    if minor > 9_000_000_000_000_000:
        raise ValueError("Monnify amount is outside supported limits.")
    return minor


def _paid_at(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Monnify verified transaction has no paidOn timestamp.")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Monnify paidOn timestamp is invalid.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _client_from_settings() -> MonnifyClient:
    if not settings.monnify_api_key or not settings.monnify_secret_key:
        raise RuntimeError("Monnify Sandbox credentials are not configured.")
    return MonnifyClient(
        api_key=settings.monnify_api_key.get_secret_value(),
        secret_key=settings.monnify_secret_key.get_secret_value(),
        base_url=settings.monnify_base_url,
    )


def process_monnify_collection_outbox_event(db: Session, *, event_id: int, provider) -> str:
    outbox = db.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id))
    if outbox is None:
        raise ValueError("Monnify collection outbox event was not found.")
    if outbox.status != OutboxEventStatus.PROCESSING:
        return "skipped"
    payload = outbox.payload if isinstance(outbox.payload, dict) else {}

    if payload.get("provider") != "monnify":
        outbox.status = OutboxEventStatus.FAILED
        outbox.locked_at = None
        outbox.last_error = "Outbox provider does not match Monnify."
        db.commit()
        return "failed"

    # The webhook is only a trigger. Sandbox notifications may be unsigned;
    # the authenticated server-to-server query below is the source of truth.
    # We must match the verified reserved-account reference before crediting.

    transaction_reference = payload.get("transaction_reference")
    account_reference = payload.get("account_reference")
    expected_payment_reference = payload.get("payment_reference")
    if not all(isinstance(x, str) and x.strip() for x in (transaction_reference, account_reference)):
        outbox.status = OutboxEventStatus.FAILED
        outbox.locked_at = None
        outbox.last_error = "Monnify webhook is missing required transaction/account references."
        db.commit()
        return "failed"

    verified = provider.verify_transaction(transaction_reference=transaction_reference)
    verified_transaction = str(verified.get("transactionReference") or "").strip()
    verified_payment = str(verified.get("paymentReference") or "").strip()
    if verified_transaction != transaction_reference or not verified_payment:
        outbox.status = OutboxEventStatus.FAILED
        outbox.locked_at = None
        outbox.last_error = "Monnify verification references do not match the webhook."
        db.commit()
        return "failed"
    if expected_payment_reference and verified_payment != expected_payment_reference:
        outbox.status = OutboxEventStatus.FAILED
        outbox.locked_at = None
        outbox.last_error = "Webhook and verified Monnify payment references do not match."
        db.commit()
        return "failed"

    verified_product = verified.get("product")
    verified_account_reference = (
        verified_product.get("reference")
        if isinstance(verified_product, dict) else None
    )
    if (
        not isinstance(verified_product, dict)
        or verified_product.get("type") != "RESERVED_ACCOUNT"
        or not isinstance(verified_account_reference, str)
        or verified_account_reference != account_reference
    ):
        outbox.status = OutboxEventStatus.FAILED
        outbox.locked_at = None
        outbox.last_error = (
            "Verified Monnify transaction is not linked to the webhook's reserved account."
        )
        db.commit()
        return "needs_review"

    payment_status = str(verified.get("paymentStatus") or "").upper()
    if payment_status in {"PENDING", "PROCESSING", "IN_PROGRESS"}:
        retry_outbox_event(db, event_id=event_id, error="Monnify transaction is not final.", retryable=True)
        db.commit()
        return "retried"
    if payment_status in {"FAILED", "EXPIRED", "REJECTED"}:
        outbox.status = OutboxEventStatus.COMPLETED
        outbox.locked_at = None
        outbox.completed_at = datetime.now(timezone.utc)
        outbox.last_error = None
        db.commit()
        return "not_paid"
    if payment_status == "REVERSED":
        outbox.status = OutboxEventStatus.FAILED
        outbox.locked_at = None
        outbox.last_error = "Monnify reports a reversed collection; operator review is required."
        db.commit()
        return "needs_review"
    if payment_status != "PAID":
        retry_outbox_event(db, event_id=event_id, error="Monnify returned an unknown transaction status.", retryable=True)
        db.commit()
        return "retried"

    currency = str(verified.get("currencyCode") or verified.get("currency") or "").upper()
    try:
        gross_minor = _minor_units(verified.get("amountPaid"))
        settlement_minor = _minor_units(verified.get("settlementAmount"))
        paid_at = _paid_at(verified.get("paidOn"))
    except ValueError as exc:
        outbox.status = OutboxEventStatus.FAILED
        outbox.locked_at = None
        outbox.last_error = str(exc)
        db.commit()
        return "needs_review"

    zero_fee_confirmed = gross_minor == settlement_minor
    supported_currency = currency == "NGN"
    event_reference = hashlib.sha256(
        f"monnify:collection:{transaction_reference}".encode("utf-8")
    ).hexdigest()
    normalized = ProviderPaymentEventRequest(
        event_reference=event_reference,
        event_type="payment.settled",
        payment_reference=verified_payment,
        account_reference=account_reference,
        amount_minor=gross_minor,
        currency_code=currency if len(currency) == 3 else "NGN",
        settlement_status="settled",
        payment_category=(
            "salary"
            if zero_fee_confirmed and supported_currency
            else "unknown"
        ),
        settled_at=paid_at,
    )
    record, _ = receive_and_process_payment_event(
        db,
        provider_name="monnify",
        event=normalized,
        raw_body=json.dumps(
            {
                "transaction_reference": transaction_reference,
                "payment_reference": verified_payment,
                "account_reference": account_reference,
                "amount_minor": gross_minor,
                "settlement_minor": settlement_minor,
                "currency": currency,
                "paid_on": paid_at.isoformat(),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8"),
    )
    if not zero_fee_confirmed:
        record.processing_error = (
            "Monnify amountPaid and settlementAmount differ. Fee treatment has "
            "not been approved; salary credit is held for finance review."
        )
    elif not supported_currency:
        record.processing_error = "Monnify collection currency is not supported for automatic salary credit."
    db.commit()

    outbox = db.get(OutboxEvent, event_id)
    if outbox is not None:
        outbox.status = OutboxEventStatus.COMPLETED
        outbox.locked_at = None
        outbox.completed_at = datetime.now(timezone.utc)
        outbox.last_error = None
        db.commit()

    if record.processing_status == PaymentEventStatus.POSTED:
        return "posted"
    if record.processing_status == PaymentEventStatus.NEEDS_REVIEW:
        return "needs_review"
    return "completed"


def run_monnify_collection_verification_batch(db: Session, *, provider, limit: int = 20) -> dict[str, int]:
    if not 1 <= limit <= 100:
        raise ValueError("Collection batch size must be between 1 and 100.")
    if settings.payment_webhook_provider != "monnify":
        return {"claimed": 0, "posted": 0, "needs_review": 0, "retried": 0, "not_paid": 0, "failed": 0, "skipped": 0}
    claimed = claim_outbox_events(db, limit=limit, event_types=(COLLECTION_EVENT_TYPE,))
    db.commit()
    counts = {"claimed": len(claimed), "posted": 0, "needs_review": 0, "retried": 0, "not_paid": 0, "completed": 0, "failed": 0, "skipped": 0}
    for event_id in claimed:
        try:
            outcome = process_monnify_collection_outbox_event(db, event_id=event_id, provider=provider)
            counts[outcome] += 1
        except MonnifyError as exc:
            db.rollback()
            retry_outbox_event(db, event_id=event_id, error=exc.code, retryable=exc.retryable)
            db.commit()
            counts["retried" if exc.retryable else "failed"] += 1
        except Exception:
            db.rollback()
            logger.exception("Monnify collection verification failed for outbox_event_id=%s", event_id)
            retry_outbox_event(db, event_id=event_id, error="Internal Monnify collection verification error.", retryable=False)
            db.commit()
            counts["failed"] += 1
    return counts


def _run_worker_cycle(provider) -> dict[str, int]:
    db = SessionLocal()
    try:
        return run_monnify_collection_verification_batch(db, provider=provider)
    finally:
        db.close()


async def run_monnify_collection_worker() -> None:
    """Continuously process verified collection events in the API process."""
    if settings.payment_webhook_provider != "monnify":
        return
    try:
        provider = _client_from_settings()
    except Exception:
        logger.exception("Monnify collection worker could not start; check sandbox configuration.")
        return
    try:
        while True:
            try:
                result = await asyncio.to_thread(_run_worker_cycle, provider)
                if result.get("claimed"):
                    logger.info("Monnify collection worker cycle: %s", result)
            except Exception:
                logger.exception("Monnify collection worker cycle failed.")
            await asyncio.sleep(5)
    finally:
        provider.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify Monnify collections before salary-ledger posting.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--batch-size", type=int, default=20)
    args = parser.parse_args()
    if not args.once:
        parser.error("Only bounded --once execution is supported.")
    provider = _client_from_settings()
    db = SessionLocal()
    try:
        print(json.dumps(run_monnify_collection_verification_batch(db, provider=provider, limit=args.batch_size), indent=2))
    finally:
        db.close()
        provider.close()


if __name__ == "__main__":
    main()
