from datetime import datetime, timedelta, timezone

from app.models.payout import OutboxEvent, OutboxEventStatus
from app.services.payout_outbox import (
    OutboxError,
    claim_outbox_events,
    complete_outbox_event,
    retry_outbox_event,
)
from app.services.payout_worker import (\n    claim_payout_dispatch_batch,\n    claim_payout_provider_event_batch,\n)
from types import SimpleNamespace
from tests.conftest import TestingSessionLocal


def _event(db, *, status=OutboxEventStatus.PENDING, attempts=0, available_at=None, locked_at=None):
    event = OutboxEvent(
        event_type="payout.dispatch_requested",
        aggregate_type="payout_transfer",
        aggregate_id="123",
        deduplication_key=f"test-outbox-{db.query(OutboxEvent).count()}",
        payload={"payout_transfer_id": 123},
        status=status,
        attempts=attempts,
        available_at=available_at or datetime.now(timezone.utc) - timedelta(seconds=1),
        locked_at=locked_at,
    )
    db.add(event)
    db.flush()
    return event


def test_claim_marks_ready_event_processing_and_increments_attempt(client):
    db = TestingSessionLocal()
    try:
        event = _event(db)
        db.commit()

        claimed = claim_outbox_events(db, now=datetime.now(timezone.utc))
        db.commit()

        db.refresh(event)
        assert claimed == [event.id]
        assert event.status == OutboxEventStatus.PROCESSING
        assert event.attempts == 1
        assert event.locked_at is not None
    finally:
        db.close()


def test_claim_recovers_stale_processing_event(client):
    db = TestingSessionLocal()
    try:
        now = datetime.now(timezone.utc)
        event = _event(
            db,
            status=OutboxEventStatus.PROCESSING,
            attempts=1,
            locked_at=now - timedelta(minutes=10),
        )
        db.commit()

        claimed = claim_outbox_events(db, now=now, stale_after_seconds=300)
        db.commit()

        db.refresh(event)
        assert claimed == [event.id]
        assert event.status == OutboxEventStatus.PROCESSING
        assert event.attempts == 2
        assert event.locked_at.replace(tzinfo=timezone.utc) == now
    finally:
        db.close()


def test_claim_does_not_reclaim_fresh_processing_event(client):
    db = TestingSessionLocal()
    try:
        now = datetime.now(timezone.utc)
        event = _event(
            db,
            status=OutboxEventStatus.PROCESSING,
            attempts=1,
            locked_at=now - timedelta(seconds=30),
        )
        db.commit()

        assert claim_outbox_events(db, now=now, stale_after_seconds=300) == []
        db.rollback()
        db.refresh(event)
        assert event.attempts == 1
    finally:
        db.close()


def test_complete_requires_processing_and_is_idempotent(client):
    db = TestingSessionLocal()
    try:
        event = _event(db)
        db.commit()
        claim_outbox_events(db)
        db.commit()

        completed = complete_outbox_event(db, event_id=event.id)
        db.commit()
        assert completed.status == OutboxEventStatus.COMPLETED
        assert completed.completed_at is not None
        assert complete_outbox_event(db, event_id=event.id).status == OutboxEventStatus.COMPLETED
    finally:
        db.close()


def test_retry_uses_bounded_backoff_and_unknown_outcome_is_terminal(client):
    db = TestingSessionLocal()
    try:
        event = _event(db)
        db.commit()
        claim_outbox_events(db)
        db.commit()

        now = datetime.now(timezone.utc)
        retried = retry_outbox_event(
            db, event_id=event.id, error="temporary", retryable=True, now=now
        )
        db.commit()
        assert retried.status == OutboxEventStatus.PENDING
        assert retried.available_at == now + timedelta(seconds=1)

        claimed = claim_outbox_events(db, now=now + timedelta(seconds=2))
        db.commit()
        assert claimed == [event.id]
        terminal = retry_outbox_event(
            db, event_id=event.id, error="provider outcome unknown", retryable=False, now=now
        )
        db.commit()
        assert terminal.status == OutboxEventStatus.FAILED
        assert terminal.locked_at is None
    finally:
        db.close()


def test_claim_exhausts_stale_event_at_attempt_limit(client):
    db = TestingSessionLocal()
    try:
        now = datetime.now(timezone.utc)
        event = _event(
            db,
            status=OutboxEventStatus.PROCESSING,
            attempts=8,
            locked_at=now - timedelta(minutes=10),
        )
        db.commit()

        assert claim_outbox_events(db, now=now, max_attempts=8) == []
        db.commit()
        db.refresh(event)
        assert event.status == OutboxEventStatus.FAILED
        assert event.locked_at is None
    finally:
        db.close()


def test_completion_rejects_pending_event(client):
    db = TestingSessionLocal()
    try:
        event = _event(db)
        db.commit()
        try:
            complete_outbox_event(db, event_id=event.id)
            assert False, "Expected OutboxError"
        except OutboxError:
            db.rollback()
    finally:
        db.close()



def test_claim_can_filter_to_specific_event_types(client):
    db = TestingSessionLocal()
    try:
        dispatch = _event(db)
        other = OutboxEvent(
            event_type="payout.provider_event_received",
            aggregate_type="payout_transfer",
            aggregate_id="456",
            deduplication_key="test-outbox-provider-event",
            payload={"provider_event_id": "evt-1"},
            status=OutboxEventStatus.PENDING,
            available_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        db.add(other)
        db.commit()

        claimed = claim_outbox_events(
            db,
            event_types=("payout.dispatch_requested",),
        )
        db.commit()

        db.refresh(dispatch)
        db.refresh(other)
        assert claimed == [dispatch.id]
        assert dispatch.status == OutboxEventStatus.PROCESSING
        assert other.status == OutboxEventStatus.PENDING
    finally:
        db.close()


def test_dispatch_batch_remains_unclaimed_when_live_gates_are_disabled(client):
    db = TestingSessionLocal()
    try:
        event = _event(db)
        db.commit()

        disabled_config = SimpleNamespace(
            payout_provider="disabled",
            payout_live_enabled=False,
            payout_funding_confirmed=False,
            paystack_secret_key=None,
            paystack_webhook_secret=None,
        )
        assert claim_payout_dispatch_batch(db, config=disabled_config) == []

        db.refresh(event)
        assert event.status == OutboxEventStatus.PENDING
        assert event.attempts == 0
    finally:
        db.close()


def test_dispatch_batch_claims_only_dispatch_events_when_gates_are_enabled(client):
    db = TestingSessionLocal()
    try:
        dispatch = _event(db)
        other = OutboxEvent(
            event_type="payout.provider_event_received",
            aggregate_type="payout_transfer",
            aggregate_id="456",
            deduplication_key="test-outbox-provider-event-enabled",
            payload={"provider_event_id": "evt-2"},
            status=OutboxEventStatus.PENDING,
            available_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        db.add(other)
        db.commit()

        enabled_config = SimpleNamespace(
            payout_provider="paystack",
            payout_live_enabled=True,
            payout_funding_confirmed=True,
            paystack_secret_key=object(),
            paystack_webhook_secret=object(),
        )
        claimed = claim_payout_dispatch_batch(db, config=enabled_config)
        db.commit()

        db.refresh(dispatch)
        db.refresh(other)
        assert claimed == [dispatch.id]
        assert dispatch.status == OutboxEventStatus.PROCESSING
        assert other.status == OutboxEventStatus.PENDING
    finally:
        db.close()


def test_provider_event_batch_can_be_claimed_without_live_dispatch_gate(client):
    db = TestingSessionLocal()
    try:
        event = OutboxEvent(
            event_type="payout.provider_event_received",
            aggregate_type="payout_transfer",
            aggregate_id="provider-ref-001",
            deduplication_key="test-provider-event-reconcile-only",
            payload={"event_id": "evt-reconcile-001"},
            status=OutboxEventStatus.PENDING,
            available_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        db.add(event)
        db.commit()

        configured_but_live_disabled = SimpleNamespace(
            payout_provider="paystack",
            paystack_secret_key=object(),
            payout_live_enabled=False,
            payout_funding_confirmed=False,
            paystack_webhook_secret=None,
        )
        claimed = claim_payout_provider_event_batch(
            db, config=configured_but_live_disabled
        )
        db.commit()
        db.refresh(event)

        assert claimed == [event.id]
        assert event.status == OutboxEventStatus.PROCESSING
        assert event.attempts == 1
    finally:
        db.close()


def test_provider_event_batch_stays_unclaimed_without_paystack_credentials(client):
    db = TestingSessionLocal()
    try:
        event = OutboxEvent(
            event_type="payout.provider_event_received",
            aggregate_type="payout_transfer",
            aggregate_id="provider-ref-002",
            deduplication_key="test-provider-event-no-credentials",
            payload={"event_id": "evt-reconcile-002"},
            status=OutboxEventStatus.PENDING,
            available_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        db.add(event)
        db.commit()

        disabled_config = SimpleNamespace(
            payout_provider="disabled",
            paystack_secret_key=None,
        )
        assert claim_payout_provider_event_batch(db, config=disabled_config) == []
        db.refresh(event)
        assert event.status == OutboxEventStatus.PENDING
        assert event.attempts == 0
    finally:
        db.close()
