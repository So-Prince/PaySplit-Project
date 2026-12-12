from datetime import datetime, timezone
from types import SimpleNamespace

from app.models.payout import (
    OutboxEvent,
    OutboxEventStatus,
    PayoutProviderEvent,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.services.payout_providers import ProviderTransfer, PayoutProviderError
from app.services.payout_provider_event_worker import (
    process_provider_event_outbox_item,
    run_payout_provider_event_batch,
)
from tests.conftest import TestingSessionLocal
from tests.test_payout_accounting import _reserve


class _VerifiedProvider:
    name = "monnify"

    def __init__(self, transfer=None, error=None):
        self.transfer = transfer
        self.error = error
        self.references = []

    def verify_transfer(self, *, reference):
        self.references.append(reference)
        if self.error:
            raise self.error
        return self.transfer


def _claimed_provider_event(db, payout, *, event_type="transfer.success"):
    event_id = f"evt-{payout.id}-001"
    provider_event = PayoutProviderEvent(
        provider="monnify",
        provider_event_id=event_id,
        event_type=event_type,
        transfer_reference=payout.transfer_reference,
        payload_sha256="a" * 64,
        processing_status="received",
    )
    outbox = OutboxEvent(
        event_type="monnify.payout.provider_event_received",
        aggregate_type="payout_transfer",
        aggregate_id=payout.transfer_reference,
        deduplication_key=f"test:webhook:{event_id}",
        payload={"event_id": event_id, "event_type": event_type},
        status=OutboxEventStatus.PROCESSING,
        attempts=1,
        locked_at=datetime.now(timezone.utc),
    )
    db.add_all([provider_event, outbox])
    db.commit()
    return outbox.id, event_id


def test_provider_event_worker_verifies_before_settlement(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        outbox_id, event_id = _claimed_provider_event(db, payout)
        provider = _VerifiedProvider(
            transfer=ProviderTransfer(
                reference=payout.transfer_reference,
                provider_code="TRF_worker_success",
                status="success",
                amount_minor=payout.amount_minor,
                currency_code=payout.currency_code,
            )
        )

        result = process_provider_event_outbox_item(
            db, outbox_event_id=outbox_id, provider=provider
        )

        payout = db.get(PayoutTransfer, payout_id)
        event = db.query(PayoutProviderEvent).filter_by(
            provider_event_id=event_id
        ).one()
        outbox = db.get(OutboxEvent, outbox_id)
        assert result == "processed"
        assert provider.references == [payout.transfer_reference]
        assert payout.status == PayoutTransferStatus.SUCCESSFUL
        assert event.processing_status == "processed"
        assert event.processed_at is not None
        assert outbox.status == OutboxEventStatus.COMPLETED
    finally:
        db.close()


def test_provider_event_mismatch_is_held_for_review_without_settlement(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        outbox_id, event_id = _claimed_provider_event(db, payout)
        provider = _VerifiedProvider(
            transfer=ProviderTransfer(
                reference=payout.transfer_reference,
                provider_code="TRF_wrong_amount",
                status="success",
                amount_minor=payout.amount_minor + 1,
                currency_code=payout.currency_code,
            )
        )

        result = process_provider_event_outbox_item(
            db, outbox_event_id=outbox_id, provider=provider
        )

        payout = db.get(PayoutTransfer, payout_id)
        event = db.query(PayoutProviderEvent).filter_by(
            provider_event_id=event_id
        ).one()
        outbox = db.get(OutboxEvent, outbox_id)
        assert result == "needs_review"
        assert payout.status == PayoutTransferStatus.CREATED
        assert payout.journal_transaction_id is None
        assert event.processing_status == "needs_review"
        assert "amount" in event.processing_error
        assert outbox.status == OutboxEventStatus.COMPLETED
    finally:
        db.close()


def test_provider_event_verification_error_is_safely_retried(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        outbox_id, event_id = _claimed_provider_event(db, payout)
        provider = _VerifiedProvider(
            error=PayoutProviderError(
                "verification unavailable", code="provider_unavailable", retryable=True
            )
        )

        result = process_provider_event_outbox_item(
            db, outbox_event_id=outbox_id, provider=provider
        )

        event = db.query(PayoutProviderEvent).filter_by(
            provider_event_id=event_id
        ).one()
        outbox = db.get(OutboxEvent, outbox_id)
        assert result == "retry_scheduled"
        assert event.processing_status == "received"
        assert outbox.status == OutboxEventStatus.PENDING
        assert outbox.locked_at is None
    finally:
        db.close()



def _pending_provider_event(db, payout, *, event_id):
    provider_event = PayoutProviderEvent(
        provider="monnify",
        provider_event_id=event_id,
        event_type="transfer.success",
        transfer_reference=payout.transfer_reference,
        payload_sha256="b" * 64,
        processing_status="received",
    )
    outbox = OutboxEvent(
        event_type="monnify.payout.provider_event_received",
        aggregate_type="payout_transfer",
        aggregate_id=payout.transfer_reference,
        deduplication_key=f"test:batch:{event_id}",
        payload={"event_id": event_id, "event_type": "transfer.success"},
        status=OutboxEventStatus.PENDING,
        attempts=0,
        locked_at=None,
    )
    db.add_all([provider_event, outbox])
    db.commit()
    return outbox


def test_provider_event_batch_verifies_monnify_events_without_enabling_dispatch(client):
    db = TestingSessionLocal()
    try:
        payout_id, _, _ = _reserve(db)
        payout = db.get(PayoutTransfer, payout_id)
        _pending_provider_event(db, payout, event_id="evt-batch-success")
        provider = _VerifiedProvider(
            transfer=ProviderTransfer(
                reference=payout.transfer_reference,
                provider_code="TRF_batch_success",
                status="success",
                amount_minor=payout.amount_minor,
                currency_code=payout.currency_code,
            )
        )
        config = SimpleNamespace(
            payout_provider="monnify",
            monnify_api_key=object(),
            monnify_secret_key=object(),
        )

        result = run_payout_provider_event_batch(
            db, provider=provider, config=config
        )

        db.refresh(payout)
        assert result == {
            "claimed": 1,
            "processed": 1,
            "needs_review": 0,
            "retry_scheduled": 0,
            "failed": 0,
        }
        assert payout.status == PayoutTransferStatus.SUCCESSFUL
        assert provider.references == [payout.transfer_reference]
    finally:
        db.close()


def test_provider_event_batch_fails_malformed_message_without_retry_loop(client):
    db = TestingSessionLocal()
    try:
        outbox = OutboxEvent(
            event_type="monnify.payout.provider_event_received",
            aggregate_type="payout_transfer",
            aggregate_id="unknown",
            deduplication_key="test:batch:malformed",
            payload={},
            status=OutboxEventStatus.PENDING,
            attempts=0,
            available_at=datetime.now(timezone.utc),
        )
        db.add(outbox)
        db.commit()
        provider = _VerifiedProvider()
        config = SimpleNamespace(
            payout_provider="monnify",
            monnify_api_key=object(),
            monnify_secret_key=object(),
        )

        result = run_payout_provider_event_batch(
            db, provider=provider, config=config
        )

        db.refresh(outbox)
        assert result == {
            "claimed": 1,
            "processed": 0,
            "needs_review": 0,
            "retry_scheduled": 0,
            "failed": 1,
        }
        assert outbox.status == OutboxEventStatus.FAILED
        assert outbox.locked_at is None
        assert provider.references == []
    finally:
        db.close()
