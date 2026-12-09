import hashlib
import hmac
from datetime import datetime, timezone

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.journal import (
    JournalTransaction, JournalTransactionStatus, LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import LedgerAccount, LedgerAccountType
from app.models.payment_event import (
    IncomingPaymentEvent, PaymentEventStatus,
)
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.user import User
from app.models.verification import (
    IdentityType, VerificationRecord, VerificationStatus,
)
from app.schemas.payment_event import ProviderPaymentEventRequest
from fastapi import HTTPException

from app.services.incoming_payments import (
    receive_and_process_payment_event,
    reconcile_incoming_payment_event,
)
from tests.conftest import TestingSessionLocal


def make_owner(db, *, approved=True):
    user = User(
        first_name="Salary",
        last_name="Owner",
        email=f"salary-owner-{datetime.now(timezone.utc).timestamp()}@example.com",
        password_hash="test-hash",
        is_email_verified=True,
        is_active=True,
    )
    db.add(user)
    db.flush()

    db.add(VerificationRecord(
        user_id=user.id,
        country_code="NG",
        identity_type=IdentityType.BVN,
        status=(
            VerificationStatus.APPROVED
            if approved else VerificationStatus.PENDING_REVIEW
        ),
        liveness_required=False,
    ))

    account = SalaryAccount(
        user_id=user.id,
        provider_name="banking_partner",
        provider_account_reference="ps-account-ref-001",
        bank_name="Test Bank",
        account_name="Salary Owner",
        account_number_encrypted="encrypted-placeholder",
        account_number_last4="1234",
        currency_code="NGN",
        status=SalaryAccountStatus.ACTIVE,
        provisioned_at=datetime.now(timezone.utc),
    )
    db.add(account)
    db.commit()
    db.refresh(user)
    db.refresh(account)
    return user, account


def make_event(
    *,
    event_ref="evt-001",
    payment_ref="pay-001",
    account_ref="ps-account-ref-001",
    amount=25000000,
    currency="NGN",
    settlement="settled",
    category="salary",
):
    return ProviderPaymentEventRequest(
        event_reference=event_ref,
        event_type=(
            "payment.settled" if settlement == "settled" else "payment.updated"
        ),
        payment_reference=payment_ref,
        account_reference=account_ref,
        amount_minor=amount,
        currency_code=currency,
        settlement_status=settlement,
        payment_category=category,
        settled_at=datetime.now(timezone.utc) if settlement == "settled" else None,
    )


def process(db, event, provider="simulation"):
    raw = event.model_dump_json().encode()
    return receive_and_process_payment_event(
        db,
        provider_name=provider,
        event=event,
        raw_body=raw,
    )


def test_settled_salary_posts_balanced_double_entry(client):
    db = TestingSessionLocal()
    try:
        user, salary_account = make_owner(db)
        record, created = process(db, make_event())
        assert created is True
        assert record.processing_status == PaymentEventStatus.POSTED
        assert record.salary_account_id == salary_account.id

        journal = db.get(JournalTransaction, record.journal_transaction_id)
        assert journal.status == JournalTransactionStatus.POSTED
        assert journal.user_id == user.id

        entries = db.scalars(
            select(LedgerEntry).where(
                LedgerEntry.journal_transaction_id == journal.id
            )
        ).all()
        assert len(entries) == 2
        assert sum(x.amount_minor for x in entries if x.direction == LedgerEntryDirection.DEBIT) == 25_000_000
        assert sum(x.amount_minor for x in entries if x.direction == LedgerEntryDirection.CREDIT) == 25_000_000

        clearing = db.get(LedgerAccount, entries[0].ledger_account_id)
        assert any(
            db.get(LedgerAccount, x.ledger_account_id).account_type == LedgerAccountType.CUSTOMER_SALARY
            and x.direction == LedgerEntryDirection.CREDIT
            for x in entries
        )
        assert clearing is not None
    finally:
        db.close()


def test_duplicate_event_id_is_idempotent(client):
    db = TestingSessionLocal()
    try:
        make_owner(db)
        event = make_event()
        first, created = process(db, event)
        second, duplicate_created = process(db, event)
        assert created is True
        assert duplicate_created is False
        assert first.id == second.id
        assert db.query(JournalTransaction).count() == 1
    finally:
        db.close()


def test_different_event_ids_for_same_payment_do_not_double_post(client):
    db = TestingSessionLocal()
    try:
        make_owner(db)
        first, _ = process(db, make_event(event_ref="evt-1"))
        second, created = process(db, make_event(event_ref="evt-2"))
        assert created is True
        assert first.journal_transaction_id == second.journal_transaction_id
        assert second.processing_status == PaymentEventStatus.DUPLICATE
        assert db.query(JournalTransaction).count() == 1
    finally:
        db.close()


def test_pending_then_settled_event_posts_only_after_settlement(client):
    db = TestingSessionLocal()
    try:
        make_owner(db)
        pending, _ = process(db, make_event(
            event_ref="evt-pending", settlement="pending"
        ))
        assert pending.processing_status == PaymentEventStatus.RECEIVED
        assert db.query(JournalTransaction).count() == 0

        settled, _ = process(db, make_event(
            event_ref="evt-settled", settlement="settled"
        ))
        assert settled.processing_status == PaymentEventStatus.POSTED
        assert db.query(JournalTransaction).count() == 1
    finally:
        db.close()


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({"category": "other"}, PaymentEventStatus.IGNORED),
        ({"category": "unknown"}, PaymentEventStatus.NEEDS_REVIEW),
        ({"currency": "USD"}, PaymentEventStatus.NEEDS_REVIEW),
        ({"account_ref": "not-ours"}, PaymentEventStatus.NEEDS_REVIEW),
    ],
)
def test_nonqualifying_or_mismatched_payments_are_not_posted(
    client, overrides, expected
):
    db = TestingSessionLocal()
    try:
        make_owner(db)
        record, _ = process(db, make_event(**overrides))
        assert record.processing_status == expected
        assert db.query(JournalTransaction).count() == 0
    finally:
        db.close()


def test_unapproved_owner_cannot_receive_salary(client):
    db = TestingSessionLocal()
    try:
        make_owner(db, approved=False)
        record, _ = process(db, make_event())
        assert record.processing_status == PaymentEventStatus.NEEDS_REVIEW
        assert db.query(JournalTransaction).count() == 0
    finally:
        db.close()


def test_webhook_hmac_uses_exact_raw_body(monkeypatch):
    from app.api.v1.endpoints.payment_webhooks import _verify_signature

    secret = "test-webhook-secret"
    monkeypatch.setattr(settings, "payment_webhook_secret", SecretStr(secret))
    body = b'{"event_reference":"evt-1"}'
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert _verify_signature(body, f"sha256={signature}") is True
    assert _verify_signature(body + b" ", f"sha256={signature}") is False
    assert _verify_signature(body, "invalid") is False


def test_review_event_can_be_reconciled_after_kyc_approval(client):
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db, approved=False)
        record, _ = process(db, make_event())
        assert record.processing_status == PaymentEventStatus.NEEDS_REVIEW

        verification = db.scalar(
            select(VerificationRecord).where(
                VerificationRecord.user_id == user.id
            )
        )
        verification.status = VerificationStatus.APPROVED
        db.commit()

        reconciled = reconcile_incoming_payment_event(db, record.id)
        assert reconciled.processing_status == PaymentEventStatus.POSTED
        assert db.query(JournalTransaction).count() == 1
    finally:
        db.close()


def test_event_reference_cannot_be_reused_with_different_payload(client):
    db = TestingSessionLocal()
    try:
        make_owner(db)
        process(db, make_event(event_ref="evt-reused", amount=10000))
        with pytest.raises(HTTPException) as error:
            process(db, make_event(event_ref="evt-reused", amount=20000))
        assert error.value.status_code == 409
        assert db.query(JournalTransaction).count() == 1
    finally:
        db.close()
