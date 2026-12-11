"""Process signed HePaid virtual-account credits after fresh provider verification."""
import argparse
import logging
import signal
import time
from datetime import datetime, timezone
from uuid import uuid4
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.models.salary_provisioning import (
    SalaryProvisioningEvent, SalaryProvisioningEventStatus,
)
from app.providers.hepaid import HePaidClient, HePaidError
from app.schemas.payment_event import ProviderPaymentEventRequest
from app.services.incoming_payments import receive_and_process_payment_event
from app.services.payout_outbox import (
    claim_outbox_events, complete_outbox_event, retry_outbox_event,
)

logger = logging.getLogger("paysplit.workers.hepaid_events")
COLLECTION_EVENT = "hepaid.virtual_account_credit_received"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validated_credit_paid_at(
    verified: dict[str, Any],
    *,
    payment_reference: str,
    expected_virtual_account_id: str,
    expected_amount: int,
    event_amount_paid: int,
    currency_code: str,
) -> datetime | None:
    """Validate the provider's authoritative credit details before ledger posting.

    The webhook is only a notification. The verification response must bind
    the same payment and virtual account, exact integer amounts, NGN currency,
    VirtualAccount source, and a timezone-aware settlement timestamp.
    """
    verified_virtual_account_id = verified.get("virtualAccountId")
    amount = verified.get("amount")
    amount_paid = verified.get("amountPaid")
    verified_currency = str(verified.get("currency") or "").upper()
    paid_at = verified.get("paidAt")
    if (
        verified.get("reference") != payment_reference
        or not isinstance(expected_virtual_account_id, str)
        or not expected_virtual_account_id
        or verified_virtual_account_id != expected_virtual_account_id
        or type(amount) is not int
        or amount != expected_amount
        or type(amount_paid) is not int
        or amount_paid <= 0
        or amount_paid != event_amount_paid
        or amount_paid != expected_amount
        or verified_currency != currency_code
        or verified.get("source") != "VirtualAccount"
        or not isinstance(paid_at, str)
    ):
        return None
    try:
        settled_at = datetime.fromisoformat(paid_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if settled_at.tzinfo is None or settled_at.utcoffset() is None:
        return None
    return settled_at.astimezone(timezone.utc)


def _validated_credit_fee_minor(
    verified: dict[str, Any],
    *,
    expected_fee_minor: int,
) -> int | None:
    """Return the verified fee only when it matches the signed event.

    HePaid documents virtual-account credits as adding amount less fee to the
    organisation balance. Until fee-bearer and settlement accounting are
    formally mapped into PaySplit's ledger, only zero-fee credits may post.
    """
    fee_minor = verified.get("fee")
    if (
        type(expected_fee_minor) is not int or expected_fee_minor < 0
        or type(fee_minor) is not int or fee_minor < 0
        or fee_minor != expected_fee_minor
    ):
        return None
    return fee_minor


def process_hepaid_collection_outbox_item(
    db: Session,
    *,
    outbox_event_id: int,
    provider: HePaidClient,
    max_attempts: int = 8,
) -> str:
    outbox = db.scalar(
        select(OutboxEvent).where(
            OutboxEvent.id == outbox_event_id
        ).with_for_update()
    )
    if outbox is None or outbox.status != OutboxEventStatus.PROCESSING:
        raise RuntimeError("A claimed HePaid collection outbox event is required.")
    if outbox.event_type != COLLECTION_EVENT:
        raise RuntimeError("Unexpected HePaid collection event type.")

    payload = outbox.payload or {}
    event_id = payload.get("event_id")
    payment_reference = payload.get("payment_reference")
    account_reference = payload.get("account_reference")
    expected_amount = payload.get("expected_amount_minor")
    event_amount_paid = payload.get("event_amount_paid_minor")
    event_fee_minor = payload.get("event_fee_minor")
    currency_code = str(payload.get("currency_code") or "").upper()
    if (
        not isinstance(event_id, str) or not event_id
        or not isinstance(payment_reference, str) or not payment_reference
        or not isinstance(account_reference, str) or not account_reference
        or type(expected_amount) is not int or expected_amount <= 0
        or type(event_amount_paid) is not int or event_amount_paid <= 0
        or type(event_fee_minor) is not int or event_fee_minor < 0
        or currency_code != "NGN"
    ):
        raise RuntimeError("HePaid collection outbox payload is incomplete or invalid.")

    event = db.scalar(
        select(SalaryProvisioningEvent).where(
            SalaryProvisioningEvent.provider_name == "hepaid",
            SalaryProvisioningEvent.event_reference == event_id,
        ).with_for_update()
    )
    if event is None:
        raise RuntimeError("HePaid collection event record was not found.")
    if event.processing_status == SalaryProvisioningEventStatus.PROCESSED:
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "already_processed"

    # Commit the claim and release row locks before calling HePaid. Verify
    # requires a fresh Idempotency-Key on every call by contract.
    db.commit()
    try:
        verified = provider.verify_transaction(
            reference=payment_reference,
            idempotency_key=f"hepaid-verify:{event_id}:{uuid4().hex}",
        )
        # The documented TransactionDto exposes virtualAccountId, not a
        # nested virtualAccount.reference. Resolve the signed webhook's
        # reference and bind the verified transaction to HePaid's account ID.
        verified_account = provider.get_virtual_account(reference=account_reference)
    except HePaidError as exc:
        db.rollback()
        # Verification is a status read with a fresh idempotency key. It is
        # safe to retry after transport ambiguity; it never creates a second
        # payment or payout.
        retryable = exc.retryable or exc.code in {
            "provider_outcome_unknown", "gateway_unavailable",
        }
        if not retryable:
            event = db.scalar(
                select(SalaryProvisioningEvent).where(
                    SalaryProvisioningEvent.provider_name == "hepaid",
                    SalaryProvisioningEvent.event_reference == event_id,
                ).with_for_update()
            )
            if event is not None:
                event.processing_status = SalaryProvisioningEventStatus.FAILED
                event.processing_error = f"HePaid verification failed: {exc.code}"[:500]
                event.processed_at = utc_now()
        retry_outbox_event(
            db, event_id=outbox_event_id,
            error=f"HePaid verification unavailable: {exc.code}",
            retryable=retryable, max_attempts=max_attempts,
        )
        db.commit()
        return "retry_scheduled" if retryable else "needs_review"

    if not isinstance(verified, dict):
        raise RuntimeError("HePaid transaction verification returned an invalid response.")

    status_value = str(verified.get("status") or "")
    if status_value != "Succeeded":
        if status_value in {"Pending"}:
            retry_outbox_event(
                db, event_id=outbox_event_id,
                error="HePaid transaction is not yet in Succeeded state.",
                retryable=True, max_attempts=max_attempts,
            )
            db.commit()
            return "retry_scheduled"
        event = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "hepaid",
                SalaryProvisioningEvent.event_reference == event_id,
            ).with_for_update()
        )
        event.processing_status = SalaryProvisioningEventStatus.FAILED
        event.processing_error = "HePaid verification did not confirm a successful virtual-account credit."
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "not_successful"

    amount_paid = verified.get("amountPaid")
    verified_currency = str(verified.get("currency") or "").upper()
    if (
        verified_account.reference != account_reference
        or verified_account.currency_code != currency_code
        or not verified_account.provider_id
    ):
        event = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "hepaid",
                SalaryProvisioningEvent.event_reference == event_id,
            ).with_for_update()
        )
        event.processing_status = SalaryProvisioningEventStatus.FAILED
        event.processing_error = "HePaid virtual-account lookup did not return a matching provider account ID."
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "needs_review"

    settled_at = _validated_credit_paid_at(
        verified,
        payment_reference=payment_reference,
        expected_virtual_account_id=verified_account.provider_id,
        expected_amount=expected_amount,
        event_amount_paid=event_amount_paid,
        currency_code=currency_code,
    )
    if settled_at is None:
        event = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "hepaid",
                SalaryProvisioningEvent.event_reference == event_id,
            ).with_for_update()
        )
        event.processing_status = SalaryProvisioningEventStatus.FAILED
        event.processing_error = "Verified HePaid transaction did not match the signed event's reference, amount, currency or source."
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "needs_review"

    verified_fee_minor = _validated_credit_fee_minor(
        verified, expected_fee_minor=event_fee_minor,
    )
    if verified_fee_minor is None:
        event = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "hepaid",
                SalaryProvisioningEvent.event_reference == event_id,
            ).with_for_update()
        )
        event.processing_status = SalaryProvisioningEventStatus.FAILED
        event.processing_error = (
            "Verified HePaid fee did not match the signed virtual-account credit event."
        )
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "needs_review"

    if verified_fee_minor > 0:
        event = db.scalar(
            select(SalaryProvisioningEvent).where(
                SalaryProvisioningEvent.provider_name == "hepaid",
                SalaryProvisioningEvent.event_reference == event_id,
            ).with_for_update()
        )
        event.processing_status = SalaryProvisioningEventStatus.FAILED
        event.processing_error = (
            "HePaid charged a non-zero virtual-account collection fee; salary "
            "posting is held until fee-bearer and net-settlement accounting are approved."
        )
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "needs_review"

    normalized = ProviderPaymentEventRequest(
        event_reference=event_id,
        event_type="payment.settled",
        payment_reference=payment_reference,
        account_reference=account_reference,
        amount_minor=amount_paid,
        currency_code=verified_currency,
        settlement_status="settled",
        payment_category="salary",
        settled_at=settled_at,
    )
    record, _ = receive_and_process_payment_event(
        db,
        provider_name="hepaid",
        event=normalized,
        raw_body=(
            f"{event_id}|{payment_reference}|{account_reference}|"
            f"{amount_paid}|{verified_currency}"
        ).encode("utf-8"),
    )
    event = db.scalar(
        select(SalaryProvisioningEvent).where(
            SalaryProvisioningEvent.provider_name == "hepaid",
            SalaryProvisioningEvent.event_reference == event_id,
        ).with_for_update()
    )
    payment_status = getattr(record.processing_status, "value", record.processing_status)
    event.processing_status = SalaryProvisioningEventStatus.PROCESSED
    event.processing_error = (
        None if payment_status in {"posted", "duplicate"}
        else "Verified payment was recorded for review; no salary balance was posted."
    )
    event.processed_at = utc_now()
    complete_outbox_event(db, event_id=outbox_event_id)
    db.commit()
    return "posted" if payment_status == "posted" else "needs_review"


def run_hepaid_collection_worker_once(
    *,
    provider: HePaidClient | None = None,
    session_factory=SessionLocal,
    batch_size: int = 20,
    max_attempts: int = 8,
) -> dict[str, int]:
    if not 1 <= batch_size <= 100:
        raise ValueError("Worker batch size must be between 1 and 100.")
    if not settings.hepaid_balance_held_settlement_confirmed:
        raise RuntimeError(
            "HePaid balance-held settlement is not confirmed; no collection events were claimed."
        )
    owns_provider = provider is None
    if owns_provider and settings.hepaid_secret_key is None:
        raise RuntimeError("HEPAID_SECRET_KEY is required; no events were claimed.")
    active_provider = provider or HePaidClient(
        secret_key=settings.hepaid_secret_key.get_secret_value(),
        base_url=settings.hepaid_base_url,
    )
    try:
        db = session_factory()
        try:
            claimed = claim_outbox_events(
                db, limit=batch_size, event_types=(COLLECTION_EVENT,),
                max_attempts=max_attempts,
            )
            db.commit()
        finally:
            db.close()

        counts = {
            "claimed": len(claimed), "posted": 0, "needs_review": 0,
            "not_successful": 0, "retry_scheduled": 0,
            "already_processed": 0, "failed": 0,
        }
        for event_id in claimed:
            item_db = session_factory()
            try:
                outcome = process_hepaid_collection_outbox_item(
                    item_db, outbox_event_id=event_id,
                    provider=active_provider, max_attempts=max_attempts,
                )
                counts[outcome] += 1
            except Exception:
                item_db.rollback()
                logger.exception("HePaid collection event %s failed.", event_id)
                retry_outbox_event(
                    item_db, event_id=event_id,
                    error="Unexpected HePaid collection worker error.",
                    retryable=False, max_attempts=max_attempts,
                )
                item_db.commit()
                counts["failed"] += 1
            finally:
                item_db.close()
        return counts
    finally:
        if owns_provider:
            active_provider.close()


def run_hepaid_collection_worker(
    *, once: bool = False, poll_interval_seconds: int = 5, batch_size: int = 20,
) -> None:
    if poll_interval_seconds < 1:
        raise ValueError("Poll interval must be at least one second.")
    stop_requested = False

    def request_stop(signum: int, frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True
        logger.info("Received shutdown signal %s.", signum)

    previous_sigint = signal.signal(signal.SIGINT, request_stop)
    previous_sigterm = signal.signal(signal.SIGTERM, request_stop)
    try:
        while not stop_requested:
            try:
                result = run_hepaid_collection_worker_once(batch_size=batch_size)
                logger.info("HePaid collection worker cycle: %s", result)
            except Exception:
                logger.exception("HePaid collection worker cycle failed.")
                if once:
                    raise
            if once or stop_requested:
                break
            time.sleep(poll_interval_seconds)
    finally:
        signal.signal(signal.SIGINT, previous_sigint)
        signal.signal(signal.SIGTERM, previous_sigterm)


def main() -> None:
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    parser = argparse.ArgumentParser(description="Process HePaid virtual-account credits.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-interval", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=20)
    args = parser.parse_args()
    run_hepaid_collection_worker(
        once=args.once, poll_interval_seconds=args.poll_interval,
        batch_size=args.batch_size,
    )


if __name__ == "__main__":
    main()
