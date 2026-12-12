from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.payout import (
    OutboxEvent,
    OutboxEventStatus,
    PayoutProviderEvent,
    PayoutTransfer,
)
from app.services.payout_outbox import (
    complete_outbox_event,
    retry_outbox_event,
)
from app.services.payout_providers import PayoutProvider, PayoutProviderError
from app.services.payout_reconciliation import (
    PayoutReconciliationError,
    apply_verified_transfer,
)


PROVIDER_EVENT_TYPE = "monnify.payout.provider_event_received"


class PayoutProviderEventWorkerError(Exception):
    """Raised when a provider-event outbox message is malformed."""


def process_provider_event_outbox_item(
    db: Session,
    *,
    outbox_event_id: int,
    provider: PayoutProvider,
    max_attempts: int = 8,
) -> str:
    """
    Verify and apply one previously claimed provider webhook event.

    The webhook payload is only a notification, not settlement evidence.
    This worker fetches the transfer from the provider API and applies the
    verified reference/amount/currency/status. The provider GET happens
    after committing the read/claim transaction, never while DB locks are
    held. The caller must claim and commit the outbox row before invoking.
    
    Returns: processed, needs_review, or retry_scheduled.
    """
    outbox = db.scalar(
        select(OutboxEvent)
        .where(OutboxEvent.id == outbox_event_id)
        .with_for_update()
    )
    if outbox is None or outbox.status != OutboxEventStatus.PROCESSING:
        raise PayoutProviderEventWorkerError(
            "A claimed provider-event outbox row is required."
        )
    if outbox.event_type != PROVIDER_EVENT_TYPE:
        raise PayoutProviderEventWorkerError(
            "Outbox row is not a provider-event notification."
        )

    event_id = str((outbox.payload or {}).get("event_id") or "")
    if not event_id:
        raise PayoutProviderEventWorkerError(
            "Provider-event outbox payload has no event identifier."
        )

    provider_event = db.scalar(
        select(PayoutProviderEvent)
        .where(
            PayoutProviderEvent.provider == provider.name,
            PayoutProviderEvent.provider_event_id == event_id,
        )
        .with_for_update()
    )
    if provider_event is None:
        raise PayoutProviderEventWorkerError(
            "The referenced provider event was not found."
        )

    payout = db.scalar(
        select(PayoutTransfer)
        .where(
            PayoutTransfer.provider == provider.name,
            PayoutTransfer.transfer_reference == provider_event.transfer_reference,
        )
    )
    if payout is None:
        provider_event.processing_status = "needs_review"
        provider_event.processing_error = (
            "No local payout matches the provider transfer reference."
        )
        provider_event.processed_at = verified_at()
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "needs_review"

    payout_id = payout.id
    transfer_reference = payout.transfer_reference

    # Release all read locks before making the provider network request.
    db.commit()

    try:
        verified = provider.verify_transfer(reference=transfer_reference)
    except PayoutProviderError as exc:
        db.rollback()
        retry_outbox_event(
            db,
            event_id=outbox_event_id,
            error=f"Provider verification unavailable: {exc.code}",
            # Retry transient provider/network errors only. Deterministic
            # invalid responses are held for operator review.
            retryable=exc.retryable,
            max_attempts=max_attempts,
        )
        db.commit()
        return "retry_scheduled"

    webhook_transaction_reference = (
        (outbox.payload or {}).get("provider_transaction_reference")
        if isinstance(outbox.payload, dict) else None
    )
    if (
        webhook_transaction_reference
        and provider_event.event_type != "REVERSED_DISBURSEMENT"
        and verified.provider_code
        and webhook_transaction_reference != verified.provider_code
    ):
        provider_event.processing_status = "needs_review"
        provider_event.processing_error = (
            "Webhook and Monnify status-query transaction references do not match."
        )
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "needs_review"

    try:
        apply_verified_transfer(
            db,
            payout_transfer_id=payout_id,
            provider_transfer=verified,
        )
    except PayoutReconciliationError as exc:
        # Roll back any partial transition before recording the review
        # outcome. A mismatch or reversal must never partially post a ledger.
        db.rollback()
        provider_event = db.scalar(
            select(PayoutProviderEvent)
            .where(
                PayoutProviderEvent.provider == provider.name,
                PayoutProviderEvent.provider_event_id == event_id,
            )
            .with_for_update()
        )
        provider_event.processing_status = "needs_review"
        provider_event.processing_error = str(exc)[:500]
        complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "needs_review"

    provider_event = db.scalar(
        select(PayoutProviderEvent)
        .where(
            PayoutProviderEvent.provider == provider.name,
            PayoutProviderEvent.provider_event_id == event_id,
        )
        .with_for_update()
    )
    provider_event.processing_status = "processed"
    provider_event.processing_error = None
    provider_event.processed_at = verified_at()
    complete_outbox_event(db, event_id=outbox_event_id)
    db.commit()
    return "processed"


def verified_at():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def run_payout_provider_event_batch(
    db: Session,
    *,
    provider: PayoutProvider,
    limit: int = 20,
    stale_after_seconds: int = 300,
    max_attempts: int = 8,
    config=None,
) -> dict[str, int]:
    """
    Claim and process one bounded batch of provider events.

    The claim is committed before any provider API calls. Each item is
    processed in its own transaction by process_provider_event_outbox_item.
    Malformed/unmatched event messages are failed rather than retried forever.
    This runner performs read-only provider verification; it never initiates
    a transfer and does not depend on live-dispatch funding gates.
    """
    from app.core.config import settings
    from app.services.payout_worker import claim_payout_provider_event_batch

    active_config = config or settings
    claimed_ids = claim_payout_provider_event_batch(
        db,
        limit=limit,
        stale_after_seconds=stale_after_seconds,
        max_attempts=max_attempts,
        config=active_config,
    )
    db.commit()

    counts = {
        "claimed": len(claimed_ids),
        "processed": 0,
        "needs_review": 0,
        "retry_scheduled": 0,
        "failed": 0,
    }

    for outbox_event_id in claimed_ids:
        try:
            outcome = process_provider_event_outbox_item(
                db,
                outbox_event_id=outbox_event_id,
                provider=provider,
                max_attempts=max_attempts,
            )
        except PayoutProviderEventWorkerError as exc:
            db.rollback()
            retry_outbox_event(
                db,
                event_id=outbox_event_id,
                error=str(exc),
                retryable=False,
                max_attempts=max_attempts,
            )
            db.commit()
            counts["failed"] += 1
        else:
            counts[outcome] += 1

    return counts
