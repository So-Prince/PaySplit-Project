from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.payout import OutboxEvent, OutboxEventStatus


class OutboxError(Exception):
    """Raised when an outbox event cannot make the requested transition."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def claim_outbox_events(
    db: Session,
    *,
    limit: int = 20,
    stale_after_seconds: int = 300,
    max_attempts: int = 8,
    now: datetime | None = None,
    event_types: tuple[str, ...] | None = None,
) -> list[int]:
    """
    Claim ready outbox rows for one worker.

    PostgreSQL's FOR UPDATE SKIP LOCKED lets multiple workers claim
    independent events. A PROCESSING row whose lease expired is eligible
    for recovery after a worker crash. The caller must commit this claim
    before performing any network I/O.
    """
    if limit < 1 or limit > 100:
        raise ValueError("Outbox claim limit must be between 1 and 100.")
    if stale_after_seconds < 30:
        raise ValueError("Outbox stale lease must be at least 30 seconds.")
    if max_attempts < 1:
        raise ValueError("Outbox max_attempts must be positive.")

    if event_types is not None and (not event_types or any(not item for item in event_types)):
        raise ValueError("event_types must contain at least one non-empty event type.")

    current = now or utc_now()
    stale_before = current - timedelta(seconds=stale_after_seconds)

    eligible = or_(
        (
            (OutboxEvent.status == OutboxEventStatus.PENDING)
            & (OutboxEvent.available_at <= current)
        ),
        (
            (OutboxEvent.status == OutboxEventStatus.PROCESSING)
            & (OutboxEvent.locked_at.is_not(None))
            & (OutboxEvent.locked_at <= stale_before)
        ),
    )
    rows = db.scalars(
        select(OutboxEvent)
        .where(eligible)
        .where(OutboxEvent.event_type.in_(event_types) if event_types is not None else True)
        .order_by(OutboxEvent.available_at, OutboxEvent.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()

    claimed: list[int] = []
    for event in rows:
        if event.attempts >= max_attempts:
            event.status = OutboxEventStatus.FAILED
            event.locked_at = None
            event.last_error = (
                (event.last_error or "Processing lease expired.")[:2000]
            )
            continue

        event.status = OutboxEventStatus.PROCESSING
        event.locked_at = current
        event.attempts += 1
        claimed.append(event.id)

    db.flush()
    return claimed


def complete_outbox_event(
    db: Session,
    *,
    event_id: int,
    now: datetime | None = None,
) -> OutboxEvent:
    event = db.scalar(
        select(OutboxEvent)
        .where(OutboxEvent.id == event_id)
        .with_for_update()
    )
    if event is None:
        raise OutboxError("Outbox event was not found.")
    if event.status == OutboxEventStatus.COMPLETED:
        return event
    if event.status != OutboxEventStatus.PROCESSING:
        raise OutboxError("Only a processing outbox event can be completed.")

    event.status = OutboxEventStatus.COMPLETED
    event.locked_at = None
    event.completed_at = now or utc_now()
    event.last_error = None
    db.flush()
    return event


def retry_outbox_event(
    db: Session,
    *,
    event_id: int,
    error: str,
    retryable: bool,
    max_attempts: int = 8,
    now: datetime | None = None,
) -> OutboxEvent:
    """
    Release a claimed event for bounded retry or move it to FAILED.

    Backoff is exponential and capped at five minutes. Unknown provider
    outcomes should be marked non-retryable here; they must be reconciled
    by provider reference before another transfer request is attempted.
    """
    event = db.scalar(
        select(OutboxEvent)
        .where(OutboxEvent.id == event_id)
        .with_for_update()
    )
    if event is None:
        raise OutboxError("Outbox event was not found.")
    if event.status == OutboxEventStatus.COMPLETED:
        return event
    if event.status != OutboxEventStatus.PROCESSING:
        raise OutboxError("Only a processing outbox event can be retried.")

    event.last_error = (error or "Outbox processing failed.")[:2000]
    event.locked_at = None
    if not retryable or event.attempts >= max_attempts:
        event.status = OutboxEventStatus.FAILED
    else:
        delay_seconds = min(2 ** max(event.attempts - 1, 0), 300)
        event.status = OutboxEventStatus.PENDING
        event.available_at = (now or utc_now()) + timedelta(
            seconds=delay_seconds
        )
    db.flush()
    return event
