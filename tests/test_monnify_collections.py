import hashlib
import hmac
import json
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.config import settings
from app.models.journal import JournalTransaction
from app.models.payment_event import IncomingPaymentEvent, PaymentEventStatus
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.services.incoming_payments import utc_now
from app.workers.monnify_collections import (
    process_monnify_collection_outbox_event,
    run_monnify_collection_verification_batch,
)
from tests.conftest import TestingSessionLocal
from tests.test_incoming_payments import make_owner


class FakeMonnifyVerifier:
    def __init__(self, response):
        self.response = response
        self.references = []

    def verify_transaction(self, *, transaction_reference):
        self.references.append(transaction_reference)
        return self.response


def _create_collection_outbox(db, account_reference, *, signed=True):
    reference = "MNFY|SANDBOX|COLLECTION|1001"
    event = OutboxEvent(
        event_type="monnify.successful_transaction",
        aggregate_type="monnify_transaction",
        aggregate_id=reference,
        deduplication_key=f"test:monnify:collection:{reference}",
        payload={
            "provider": "monnify",
            "event_type": "SUCCESSFUL_TRANSACTION",
            "event_reference": hashlib.sha256(reference.encode()).hexdigest(),
            "transaction_reference": reference,
            "payment_reference": "MNFY|SANDBOX|PAYMENT|1001",
            "account_reference": account_reference,
            "signature_verified": signed,
        },
        status=OutboxEventStatus.PENDING,
        attempts=0,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def _verified_response(*, amount="250000.00", settlement="250000.00", status="PAID"):
    return {
        "transactionReference": "MNFY|SANDBOX|COLLECTION|1001",
        "paymentReference": "MNFY|SANDBOX|PAYMENT|1001",
        "paymentStatus": status,
        "amountPaid": amount,
        "settlementAmount": settlement,
        "currencyCode": "NGN",
        "paidOn": "2026-12-12T10:30:00.000+0000",
        "product": {
            "type": "RESERVED_ACCOUNT",
            "reference": "ps_dva_owner_123456789",
        },
    }


def test_signed_monnify_collection_is_verified_then_posts_salary_once(client, monkeypatch):
    monkeypatch.setattr(settings, "payment_webhook_provider", "monnify")
    db = TestingSessionLocal()
    try:
        user, salary_account = make_owner(db)
        salary_account.provider_name = "monnify"
        salary_account.provider_account_reference = "ps_dva_owner_123456789"
        db.commit()
        outbox = _create_collection_outbox(db, salary_account.provider_account_reference)
        verifier = FakeMonnifyVerifier(_verified_response())

        result = run_monnify_collection_verification_batch(db, provider=verifier)
        assert result["posted"] == 1
        assert verifier.references == ["MNFY|SANDBOX|COLLECTION|1001"]
        record = db.scalar(select(IncomingPaymentEvent).where(
            IncomingPaymentEvent.provider_name == "monnify",
            IncomingPaymentEvent.payment_reference == "MNFY|SANDBOX|PAYMENT|1001",
        ))
        assert record is not None
        assert record.processing_status == PaymentEventStatus.POSTED
        assert record.amount_minor == 25_000_000
        assert db.query(JournalTransaction).filter_by(
            source_system="monnify",
            source_reference="MNFY|SANDBOX|PAYMENT|1001",
        ).count() == 1
        db.refresh(outbox)
        assert outbox.status == OutboxEventStatus.COMPLETED
    finally:
        db.close()


def test_monnify_collection_with_unverified_fee_is_held_for_review(client, monkeypatch):
    monkeypatch.setattr(settings, "payment_webhook_provider", "monnify")
    db = TestingSessionLocal()
    try:
        _, salary_account = make_owner(db)
        salary_account.provider_name = "monnify"
        salary_account.provider_account_reference = "ps_dva_owner_123456789"
        db.commit()
        _create_collection_outbox(db, salary_account.provider_account_reference)
        verifier = FakeMonnifyVerifier(_verified_response(
            amount="250000.00",
            settlement="249000.00",
        ))

        result = run_monnify_collection_verification_batch(db, provider=verifier)
        assert result["needs_review"] == 1
        record = db.scalar(select(IncomingPaymentEvent).where(
            IncomingPaymentEvent.provider_name == "monnify"
        ))
        assert record is not None
        assert record.processing_status == PaymentEventStatus.NEEDS_REVIEW
        assert "Fee treatment" in record.processing_error
        assert db.query(JournalTransaction).filter_by(source_system="monnify").count() == 0
    finally:
        db.close()


def test_unsigned_sandbox_webhook_is_credited_only_after_server_verification(client, monkeypatch):
    monkeypatch.setattr(settings, "payment_webhook_provider", "monnify")
    db = TestingSessionLocal()
    try:
        _, salary_account = make_owner(db)
        salary_account.provider_name = "monnify"
        salary_account.provider_account_reference = "ps_dva_owner_123456789"
        db.commit()
        outbox = _create_collection_outbox(
            db, salary_account.provider_account_reference, signed=False
        )
        verifier = FakeMonnifyVerifier(_verified_response())

        result = run_monnify_collection_verification_batch(db, provider=verifier)
        assert result["posted"] == 1
        assert verifier.references == ["MNFY|SANDBOX|COLLECTION|1001"]
        record = db.scalar(select(IncomingPaymentEvent).where(
            IncomingPaymentEvent.provider_name == "monnify"
        ))
        assert record is not None
        assert record.processing_status == PaymentEventStatus.POSTED
        assert db.query(JournalTransaction).filter_by(source_system="monnify").count() == 1
        db.refresh(outbox)
        assert outbox.status == OutboxEventStatus.COMPLETED
    finally:
        db.close()


def test_pending_monnify_collection_is_retried_without_ledger_posting(client, monkeypatch):
    monkeypatch.setattr(settings, "payment_webhook_provider", "monnify")
    db = TestingSessionLocal()
    try:
        _, salary_account = make_owner(db)
        salary_account.provider_name = "monnify"
        salary_account.provider_account_reference = "ps_dva_owner_123456789"
        db.commit()
        outbox = _create_collection_outbox(db, salary_account.provider_account_reference)
        verifier = FakeMonnifyVerifier(_verified_response(status="PENDING"))

        result = run_monnify_collection_verification_batch(db, provider=verifier)
        assert result["retried"] == 1
        assert db.query(JournalTransaction).filter_by(source_system="monnify").count() == 0
        db.refresh(outbox)
        assert outbox.status == OutboxEventStatus.PENDING
    finally:
        db.close()
