from sqlalchemy import select

from app.models.payout import OutboxEvent, OutboxEventStatus
from app.models.salary_provisioning import (
    SalaryProvisioningEvent,
    SalaryProvisioningEventStatus,
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from app.workers.salary_accounts import (
    IDENTIFICATION_OUTBOX_EVENT,
    process_identification_outbox_item,
)
from tests.conftest import TestingSessionLocal
from tests.test_onboarding import _create_user


class FakePaystackSalaryProvider:
    provider_name = "paystack"

    def __init__(self, *, error=False):
        self.calls = []
        self.error = error

    def assign_dedicated_account(self, *, customer_code):
        self.calls.append(customer_code)
        if self.error:
            raise RuntimeError("provider timeout")
        return {"assignment_requested": True}


def _seed_identification_event(*, event_type="customeridentification.success", requires_reconciliation=False):
    user_id, _ = _create_user(email=f"salary-worker-{event_type}-{requires_reconciliation}@example.com")
    db = TestingSessionLocal()
    try:
        request = SalaryProvisioningRequest(
            user_id=user_id,
            idempotency_key=f"salary-worker-key-{event_type}-{requires_reconciliation}-0001",
            provider_name="paystack",
            provider_request_reference=f"CUS_worker_{user_id}",
            status=SalaryProvisioningStatus.PENDING,
            requires_reconciliation=requires_reconciliation,
            is_simulated=False,
        )
        db.add(request)
        db.flush()
        event = SalaryProvisioningEvent(
            provisioning_request_id=request.id,
            provider_name="paystack",
            event_reference=f"worker-event-{user_id}",
            event_type=event_type,
            processing_status=SalaryProvisioningEventStatus.RECEIVED,
            is_simulated=False,
        )
        db.add(event)
        db.flush()
        outbox = OutboxEvent(
            event_type=IDENTIFICATION_OUTBOX_EVENT,
            aggregate_type="salary_provisioning_event",
            aggregate_id=str(event.id),
            deduplication_key=f"salary-worker-event-{user_id}",
            payload={
                "provider": "paystack",
                "event_id": event.id,
                "event_type": event_type,
                "provisioning_request_id": request.id,
                "customer_code": request.provider_request_reference,
            },
            status=OutboxEventStatus.PROCESSING,
            attempts=1,
        )
        db.add(outbox)
        db.commit()
        return request.id, event.id, outbox.id
    finally:
        db.close()


def test_identification_success_requests_dva_assignment_once():
    request_id, event_id, outbox_id = _seed_identification_event()
    provider = FakePaystackSalaryProvider()
    db = TestingSessionLocal()
    try:
        outcome = process_identification_outbox_item(
            db,
            outbox_event_id=outbox_id,
            provider=provider,
        )
        assert outcome == "assignment_requested"
        assert len(provider.calls) == 1
    finally:
        db.close()

    db = TestingSessionLocal()
    try:
        request = db.get(SalaryProvisioningRequest, request_id)
        event = db.get(SalaryProvisioningEvent, event_id)
        outbox = db.get(OutboxEvent, outbox_id)
        assert request.requires_reconciliation is True
        assert request.status == SalaryProvisioningStatus.PENDING
        assert event.processing_status == SalaryProvisioningEventStatus.PROCESSED
        assert outbox.status == OutboxEventStatus.COMPLETED
    finally:
        db.close()


def test_identification_failure_marks_provisioning_failed_without_assignment():
    request_id, event_id, outbox_id = _seed_identification_event(
        event_type="customeridentification.failed"
    )
    provider = FakePaystackSalaryProvider()
    db = TestingSessionLocal()
    try:
        outcome = process_identification_outbox_item(
            db,
            outbox_event_id=outbox_id,
            provider=provider,
        )
        assert outcome == "identification_failed"
        assert provider.calls == []
    finally:
        db.close()

    db = TestingSessionLocal()
    try:
        request = db.get(SalaryProvisioningRequest, request_id)
        event = db.get(SalaryProvisioningEvent, event_id)
        assert request.status == SalaryProvisioningStatus.FAILED
        assert request.failure_code == "paystack_customer_identification_failed"
        assert request.requires_reconciliation is False
        assert event.processing_status == SalaryProvisioningEventStatus.PROCESSED
    finally:
        db.close()


def test_unknown_assignment_outcome_is_not_blindly_retried():
    request_id, event_id, outbox_id = _seed_identification_event()
    provider = FakePaystackSalaryProvider(error=True)
    db = TestingSessionLocal()
    try:
        outcome = process_identification_outbox_item(
            db,
            outbox_event_id=outbox_id,
            provider=provider,
        )
        assert outcome == "needs_reconciliation"
        assert len(provider.calls) == 1
    finally:
        db.close()

    db = TestingSessionLocal()
    try:
        request = db.get(SalaryProvisioningRequest, request_id)
        event = db.get(SalaryProvisioningEvent, event_id)
        outbox = db.get(OutboxEvent, outbox_id)
        assert request.status == SalaryProvisioningStatus.PENDING
        assert request.requires_reconciliation is True
        assert event.processing_status == SalaryProvisioningEventStatus.FAILED
        assert outbox.status == OutboxEventStatus.COMPLETED
    finally:
        db.close()


def test_previously_uncertain_request_does_not_repeat_assignment():
    request_id, event_id, outbox_id = _seed_identification_event(
        requires_reconciliation=True
    )
    provider = FakePaystackSalaryProvider()
    db = TestingSessionLocal()
    try:
        outcome = process_identification_outbox_item(
            db,
            outbox_event_id=outbox_id,
            provider=provider,
        )
        assert outcome == "needs_reconciliation"
        assert provider.calls == []
    finally:
        db.close()

    db = TestingSessionLocal()
    try:
        event = db.get(SalaryProvisioningEvent, event_id)
        assert event.processing_status == SalaryProvisioningEventStatus.FAILED
    finally:
        db.close()
