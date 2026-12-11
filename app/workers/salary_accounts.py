"""Asynchronous Paystack salary-account provisioning event worker.

Customer-identification webhooks are notifications only. This worker requests
DVA assignment after a verified success event. It persists an
assignment-started/reconciliation marker before making the provider request,
so an interrupted or ambiguous operation is never blindly repeated.
"""
import argparse
import logging
import signal
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.models.salary_provisioning import (
    SalaryProvisioningEvent,
    SalaryProvisioningEventStatus,
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from app.providers.salary_accounts.factory import get_salary_account_provider
from app.services.payout_outbox import claim_outbox_events, complete_outbox_event

logger = logging.getLogger("paysplit.workers.salary_accounts")
IDENTIFICATION_OUTBOX_EVENT = "salary_account.customer_identification_received"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def process_identification_outbox_item(
    db: Session,
    *,
    outbox_event_id: int,
    provider,
) -> str:
    """Process one claimed identification event without blind provider retries."""
    outbox = db.scalar(
        select(OutboxEvent)
        .where(OutboxEvent.id == outbox_event_id)
        .with_for_update()
    )
    if outbox is None or outbox.status != OutboxEventStatus.PROCESSING:
        raise RuntimeError("A claimed salary-account event is required.")
    if outbox.event_type != IDENTIFICATION_OUTBOX_EVENT:
        raise RuntimeError("Unexpected salary-account outbox event type.")

    payload = outbox.payload or {}
    try:
        event_id = int(payload.get("event_id"))
    except (TypeError, ValueError):
        raise RuntimeError("Outbox payload has no valid event identifier.")

    event = db.scalar(
        select(SalaryProvisioningEvent)
        .where(SalaryProvisioningEvent.id == event_id)
        .with_for_update()
    )
    if (
        event is None
        or event.provider_name != "paystack"
        or event.event_type != payload.get("event_type")
    ):
        raise RuntimeError("Paystack provisioning event was not found or did not match the outbox event.")

    if event.processing_status == SalaryProvisioningEventStatus.PROCESSED:
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "already_processed"

    request_id = event.provisioning_request_id
    if request_id is None:
        event.processing_status = SalaryProvisioningEventStatus.FAILED
        event.processing_error = "No provisioning request matched the provider customer reference."
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "needs_reconciliation"

    provisioning = db.scalar(
        select(SalaryProvisioningRequest)
        .where(SalaryProvisioningRequest.id == request_id)
        .with_for_update()
    )
    if (
        provisioning is None
        or provisioning.provider_name != "paystack"
        or provisioning.provider_request_reference != payload.get("customer_code")
        or provisioning.status != SalaryProvisioningStatus.PENDING
    ):
        event.processing_status = SalaryProvisioningEventStatus.FAILED
        event.processing_error = "Provisioning request does not match the verified provider event."
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "needs_reconciliation"

    if event.event_type == "customeridentification.failed":
        provisioning.status = SalaryProvisioningStatus.FAILED
        provisioning.failure_code = "paystack_customer_identification_failed"
        provisioning.failure_message = "Paystack could not validate the customer's linked bank account."
        provisioning.requires_reconciliation = False
        provisioning.completed_at = utc_now()
        event.processing_status = SalaryProvisioningEventStatus.PROCESSED
        event.processing_error = None
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "identification_failed"

    if event.event_type != "customeridentification.success":
        raise RuntimeError("Unsupported Paystack customer-identification event.")

    # This flag is committed before the provider POST. If the process crashes
    # or the provider response is ambiguous, a recovered outbox lease must
    # not issue a second DVA assignment request.
    if provisioning.requires_reconciliation:
        event.processing_status = SalaryProvisioningEventStatus.FAILED
        event.processing_error = (
            "A prior provider operation is unresolved; DVA assignment was not repeated."
        )
        event.processed_at = utc_now()
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "needs_reconciliation"

    provisioning.requires_reconciliation = True
    db.commit()

    try:
        provider.assign_dedicated_account(
            customer_code=provisioning.provider_request_reference
        )
    except Exception:
        db.rollback()
        event = db.scalar(
            select(SalaryProvisioningEvent)
            .where(SalaryProvisioningEvent.id == event_id)
            .with_for_update()
        )
        if event is not None:
            event.processing_status = SalaryProvisioningEventStatus.FAILED
            event.processing_error = (
                "DVA assignment outcome is unknown; reconcile with Paystack before retry."
            )
            event.processed_at = utc_now()
        outbox = db.scalar(
            select(OutboxEvent)
            .where(OutboxEvent.id == outbox_event_id)
            .with_for_update()
        )
        if outbox is not None and outbox.status == OutboxEventStatus.PROCESSING:
            complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "needs_reconciliation"

    event = db.scalar(
        select(SalaryProvisioningEvent)
        .where(SalaryProvisioningEvent.id == event_id)
        .with_for_update()
    )
    event.processing_status = SalaryProvisioningEventStatus.PROCESSED
    event.processing_error = None
    event.processed_at = utc_now()
    complete_outbox_event(db, event_id=outbox_event_id)
    db.commit()
    return "assignment_requested"


def run_salary_account_worker_once(
    *,
    provider=None,
    config=settings,
    session_factory=SessionLocal,
    batch_size: int = 20,
) -> dict[str, int]:
    if batch_size < 1 or batch_size > 100:
        raise ValueError("Worker batch size must be between 1 and 100.")
    if config.salary_account_provider != "paystack":
        raise RuntimeError("Salary-account worker requires SALARY_ACCOUNT_PROVIDER=paystack.")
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
                event_types=(IDENTIFICATION_OUTBOX_EVENT,),
            )
            db.commit()
        finally:
            db.close()

        counts = {
            "claimed": len(claimed),
            "assignment_requested": 0,
            "identification_failed": 0,
            "needs_reconciliation": 0,
            "already_processed": 0,
            "failed": 0,
        }
        for event_id in claimed:
            item_db = session_factory()
            try:
                outcome = process_identification_outbox_item(
                    item_db,
                    outbox_event_id=event_id,
                    provider=active_provider,
                )
                counts[outcome] += 1
            except Exception:
                item_db.rollback()
                logger.exception("Salary-account outbox event %s failed.", event_id)
                counts["failed"] += 1
            finally:
                item_db.close()
        return counts
    finally:
        if owns_provider:
            close = getattr(active_provider, "close", None)
            if close is not None:
                close()


def run_salary_account_worker(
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
                result = run_salary_account_worker_once(batch_size=batch_size)
                logger.info("Salary-account worker cycle completed: %s", result)
            except Exception:
                logger.exception("Salary-account worker cycle failed.")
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
        description="Process Paystack salary-account identification events."
    )
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-interval", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=20)
    args = parser.parse_args()
    run_salary_account_worker(
        once=args.once,
        poll_interval_seconds=args.poll_interval,
        batch_size=args.batch_size,
    )


if __name__ == "__main__":
    main()
