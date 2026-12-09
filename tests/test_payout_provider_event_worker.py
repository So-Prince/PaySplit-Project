from datetime import datetime, timezone

from app.models.payout import (
    OutboxEvent,
    OutboxEventStatus,
    PayoutProviderEvent,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.services.payout_providers import ProviderTransfer, PayoutProviderError
from app.services.payout_provider_event_worker import process_provider_event_outbox_item
from tests.conftest import TestingSessionLocal
from tests.test_payout_accounting import _reserve


class _VerifiedProvider:
    name = "paystack"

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
        provider="paystack",
        provider_event_id=event_id,
        event_type=event_type,
        transfer_reference=payout.transfer_reference,
        payload_sha256="a" * 64,
        processing_status="received",
    )
    outbox = OutboxEvent(
        event_type="payout.provider_event_received",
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
                "verification unavailable", code="provider_unavailable"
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
