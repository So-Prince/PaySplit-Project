from cryptography.fernet import Fernet
from datetime import datetime, timezone
from sqlalchemy import select

from app.core.config import settings
from app.models.journal import JournalTransaction
from app.models.payment_event import (
    IncomingPaymentEvent,
    PaymentCategory,
    PaymentEventStatus,
    PaymentSettlementStatus,
)
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.services.salary_account_encryption import encrypt_salary_account_number
from app.workers.paystack_salary_payments import (
    CHARGE_OUTBOX_EVENT,
    process_charge_outbox_item,
)
from pydantic import SecretStr
from tests.conftest import TestingSessionLocal
from tests.test_onboarding import _create_user


class FakeVerifiedPaystack:
    def __init__(self, *, receiver_account_number="0123456789"):
        self.references = []
        self.receiver_account_number = receiver_account_number

    def verify_transaction(self, *, reference):
        self.references.append(reference)
        return {
            "reference": reference,
            "amount_minor": 250000,
            "currency_code": "NGN",
            "customer_code": "CUS_salary_credit_001",
            "receiver_account_number": self.receiver_account_number,
            "channel": "dedicated_nuban",
            "paid_at": "2026-12-10T08:00:00.000Z",
        }


def _seed_charge(monkeypatch):
    monkeypatch_key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "salary_account_encryption_key", SecretStr(monkeypatch_key))
    user_id, _ = _create_user(email="paystack-charge-worker@example.com")
    db = TestingSessionLocal()
    try:
        account = SalaryAccount(
            user_id=user_id,
            provider_name="paystack",
            provider_account_reference="CUS_salary_credit_001",
            bank_name="Test Bank",
            account_name="PAYSTACK/TEST USER",
            account_number_encrypted=encrypt_salary_account_number("0123456789"),
            account_number_last4="6789",
            currency_code="NGN",
            status=SalaryAccountStatus.ACTIVE,
            provisioned_at=datetime.now(timezone.utc),
        )
        db.add(account)
        db.flush()
        outbox = OutboxEvent(
            event_type=CHARGE_OUTBOX_EVENT,
            aggregate_type="paystack_transaction",
            aggregate_id="T_CHARGE_WORKER_001",
            deduplication_key="paystack:salary-account:charge:worker-test-001",
            payload={
                "provider": "paystack",
                "event_reference": "paystack-charge-worker-event-001",
                "payment_reference": "T_CHARGE_WORKER_001",
            },
            status=OutboxEventStatus.PROCESSING,
            attempts=1,
        )
        db.add(outbox)
        db.commit()
        return user_id, account.id, outbox.id
    finally:
        db.close()


def test_verified_dva_charge_is_recorded_pending_without_salary_posting(monkeypatch):
    user_id, account_id, outbox_id = _seed_charge(monkeypatch)
    provider = FakeVerifiedPaystack()
    db = TestingSessionLocal()
    try:
        outcome = process_charge_outbox_item(
            db,
            outbox_event_id=outbox_id,
            provider=provider,
        )
        assert outcome == "recorded_pending"
        assert provider.references == ["T_CHARGE_WORKER_001"]
    finally:
        db.close()

    db = TestingSessionLocal()
    try:
        event = db.scalar(
            select(IncomingPaymentEvent).where(
                IncomingPaymentEvent.payment_reference == "T_CHARGE_WORKER_001"
            )
        )
        outbox = db.get(OutboxEvent, outbox_id)
        assert event is not None
        assert event.salary_account_id == account_id
        assert event.settlement_status == PaymentSettlementStatus.PENDING
        assert event.payment_category == PaymentCategory.UNKNOWN
        assert event.processing_status == PaymentEventStatus.RECEIVED
        assert event.journal_transaction_id is None
        assert outbox.status == OutboxEventStatus.COMPLETED
        assert db.scalar(select(JournalTransaction).where(
            JournalTransaction.source_reference == "T_CHARGE_WORKER_001"
        )) is None
    finally:
        db.close()


def test_verified_charge_with_account_number_mismatch_goes_to_review(monkeypatch):
    _user_id, _account_id, outbox_id = _seed_charge(monkeypatch)
    provider = FakeVerifiedPaystack(receiver_account_number="9999999999")
    db = TestingSessionLocal()
    try:
        outcome = process_charge_outbox_item(
            db,
            outbox_event_id=outbox_id,
            provider=provider,
        )
        assert outcome == "needs_review"
    finally:
        db.close()

    db = TestingSessionLocal()
    try:
        event = db.scalar(
            select(IncomingPaymentEvent).where(
                IncomingPaymentEvent.payment_reference == "T_CHARGE_WORKER_001"
            )
        )
        assert event is not None
        assert event.processing_status == PaymentEventStatus.NEEDS_REVIEW
        assert event.journal_transaction_id is None
    finally:
        db.close()
