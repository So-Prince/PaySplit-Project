"""Read-only Paystack transaction verification for salary-account credits.

A verified charge.success notification is not treated as merchant settlement
or proof that the payment is salary. The worker records a pending, unknown
payment event and never posts a ledger entry or triggers a split.
"""
import argparse
import json
import logging
import signal
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.models.payment_event import PaymentEventStatus
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.providers.salary_accounts.factory import get_salary_account_provider
from app.services.payout_outbox import (
    claim_outbox_events,
    complete_outbox_event,
    retry_outbox_event,
)
from app.services.salary_account_encryption import (
    SalaryAccountEncryptionError,
    decrypt_salary_account_number,
)
from app.services.incoming_payments import receive_and_process_payment_event
from app.schemas.payment_event import ProviderPaymentEventRequest

logger = logging.getLogger("paysplit.workers.paystack_salary_payments")
CHARGE_OUTBOX_EVENT = "salary_account.paystack_charge_received"


def process_charge_outbox_item(
    db: Session,
    *,
    outbox_event_id: int,
    provider,
    max_attempts: int = 8,
) -> str:
    outbox = db.scalar(
        select(OutboxEvent)
        .where(OutboxEvent.id == outbox_event_id)
        .with_for_update()
    )
    if outbox is None or outbox.status != OutboxEventStatus.PROCESSING:
        raise RuntimeError("A claimed Paystack charge outbox event is required.")
    if outbox.event_type != CHARGE_OUTBOX_EVENT:
        raise RuntimeError("Unexpected Paystack charge outbox event type.")

    payload = outbox.payload or {}
    reference = payload.get("payment_reference")
    event_reference = payload.get("event_reference")
    if (
        not isinstance(reference, str)
        or not reference.strip()
        or not isinstance(event_reference, str)
        or not event_reference.strip()
    ):
        raise RuntimeError("Paystack charge outbox payload is incomplete.")

    # Release the row lock before making the provider's read-only verify call.
    db.commit()
    try:
        verified = provider.verify_transaction(reference=reference)
    except Exception as exc:
        db.rollback()
        retry_outbox_event(
            db,
            event_id=outbox_event_id,
            error="Paystack transaction verification is temporarily unavailable.",
            retryable=True,
            max_attempts=max_attempts,
        )
        db.commit()
        return "retry_scheduled"

    customer_code = verified["customer_code"]
    salary_account = db.scalar(
        select(SalaryAccount).where(
            SalaryAccount.provider_name == "paystack",
            SalaryAccount.provider_account_reference == customer_code,
            SalaryAccount.status == SalaryAccountStatus.ACTIVE,
        )
    )

    account_matches = False
    if salary_account is not None:
        try:
            expected_account_number = decrypt_salary_account_number(
                salary_account.account_number_encrypted
            )
            account_matches = (
                expected_account_number == verified["receiver_account_number"]
            )
        except SalaryAccountEncryptionError:
            account_matches = False

    normalized = ProviderPaymentEventRequest(
        event_reference=event_reference,
        event_type="payment.updated",
        payment_reference=verified["reference"],
        account_reference=customer_code,
        amount_minor=verified["amount_minor"],
        currency_code=verified["currency_code"],
        # charge.success confirms a successful transaction, not that the
        # funds have completed PaySplit's separate Model A funding movement.
        settlement_status="pending",
        # Paystack does not identify whether this credit is salary. Keep it
        # unknown until a compliant classification/review process exists.
        payment_category="unknown",
        settled_at=None,
    )
    safe_normalized_body = json.dumps(
        {
            "provider": "paystack",
            "event_reference": event_reference,
            "payment_reference": verified["reference"],
            "customer_code": customer_code,
            "amount_minor": verified["amount_minor"],
            "currency_code": verified["currency_code"],
            "settlement_status": "pending",
            "payment_category": "unknown",
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    record, _ = receive_and_process_payment_event(
        db,
        provider_name="paystack",
        event=normalized,
        raw_body=safe_normalized_body,
    )

    if account_matches and record.processing_status not in {
        PaymentEventStatus.POSTED,
        PaymentEventStatus.DUPLICATE,
        PaymentEventStatus.IGNORED,
    }:
        record.salary_account_id = salary_account.id

    if record.processing_status not in {
        PaymentEventStatus.POSTED,
        PaymentEventStatus.DUPLICATE,
        PaymentEventStatus.IGNORED,
    } and not account_matches:
        record.processing_status = PaymentEventStatus.NEEDS_REVIEW
        record.processing_error = (
            "Verified Paystack credit did not match an active local DVA account."
        )
    elif record.processing_status == PaymentEventStatus.RECEIVED:
        record.processing_error = (
            "Awaiting confirmed merchant funding settlement and salary classification."
        )

    complete_outbox_event(db, event_id=outbox_event_id)
    db.commit()
    return "recorded_pending" if account_matches else "needs_review"


def run_paystack_salary_payment_worker_once(
    *,
    provider=None,
    config=settings,
    session_factory=SessionLocal,
    batch_size: int = 20,
) -> dict[str, int]:
    if batch_size < 1 or batch_size > 100:
        raise ValueError("Worker batch size must be between 1 and 100.")
    if config.salary_account_provider != "paystack":
        raise RuntimeError("Salary payment worker requires SALARY_ACCOUNT_PROVIDER=paystack.")
    if config.paystack_secret_key is None:
        raise RuntimeError("PAYSTACK_SECRET_KEY is required; no events were claimed.")

    owns_provider = provider is None
    active_provider = provider or get_salary_account_provider()
    try:
        db = session_factory()
        try:
            claimed = claim_outbox_events(
                db,
                limit=batch_size,
                event_types=(CHARGE_OUTBOX_EVENT,),
            )
            db.commit()
        finally:
            db.close()

        counts = {
            "claimed": len(claimed),
            "recorded_pending": 0,
            "needs_review": 0,
            "retry_scheduled": 0,
            "failed": 0,
        }
        for event_id in claimed:
            item_db = session_factory()
            try:
                outcome = process_charge_outbox_item(
                    item_db,
                    outbox_event_id=event_id,
                    provider=active_provider,
                )
                counts[outcome] += 1
            except Exception:
                item_db.rollback()
                logger.exception("Paystack charge outbox event %s failed.", event_id)
                counts["failed"] += 1
            finally:
                item_db.close()
        return counts
    finally:
        if owns_provider:
            close = getattr(active_provider, "close", None)
            if close is not None:
                close()


def run_paystack_salary_payment_worker(
    *,
    once: bool = False,
    poll_interval_seconds: int = 5,
    batch_size: int = 20,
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
                result = run_paystack_salary_payment_worker_once(
                    batch_size=batch_size
                )
                logger.info("Paystack salary payment cycle completed: %s", result)
            except Exception:
                logger.exception("Paystack salary payment worker cycle failed.")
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
    parser = argparse.ArgumentParser(
        description="Verify Paystack salary-account credit notifications."
    )
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-interval", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=20)
    args = parser.parse_args()
    run_paystack_salary_payment_worker(
        once=args.once,
        poll_interval_seconds=args.poll_interval,
        batch_size=args.batch_size,
    )


if __name__ == "__main__":
    main()
