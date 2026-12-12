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
from app.models.destinations import Beneficiary, BeneficiaryCategory
from app.models.split_rule import AllocationType, SplitRule, SplitRuleStatus
from app.models.payout import OutboxEvent, PayoutTransfer, PayoutTransferStatus
from app.models.notification import Notification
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

from app.models.split_execution import (
    SplitExecution,
    SplitExecutionType,
    SplitExecutionStatus,
    SplitAllocation,
    SplitAllocationStatus,
)
from app.services.split_execution import (
    execute_split_for_salary_receipt,
    _minor_units,
    _percentage_minor,
)
from decimal import Decimal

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
        provider_name="dojah",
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

        notifications = db.scalars(
            select(Notification)
            .where(Notification.user_id == user.id)
            .order_by(Notification.id.asc())
        ).all()
        assert [item.notification_type for item in notifications] == [
            "split_execution_completed",
            "salary_received",
        ]
        assert all(item.read_at is None for item in notifications)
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
    from app.api.v1.endpoints.payment_webhooks import _valid_signature

    secret = "test-monnify-webhook-secret"
    monkeypatch.setattr(settings, "monnify_secret_key", SecretStr(secret))
    monkeypatch.setattr(settings, "monnify_env", "production")
    body = b'{"eventType":"SUCCESSFUL_TRANSACTION"}'
    signature = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
    assert _valid_signature(body, signature) is True
    assert _valid_signature(body + b" ", signature) is False
    assert _valid_signature(body, "invalid") is False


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
def test_salary_receipt_creates_automatic_split_execution(client):
    db = TestingSessionLocal()

    try:
        user, _ = make_owner(db)

        record, created = process(db, make_event())

        assert created is True
        assert record.processing_status == PaymentEventStatus.POSTED

        execution = db.scalar(
            select(SplitExecution).where(
                SplitExecution.salary_receipt_transaction_id
                == record.journal_transaction_id,
                SplitExecution.execution_type
                == SplitExecutionType.AUTOMATIC,
            )
        )

        assert execution is not None
        assert execution.user_id == user.id
        assert execution.original_salary_minor == 25_000_000
        assert execution.available_minor == 25_000_000
        assert execution.allocated_minor == 0
        assert execution.remaining_minor == 25_000_000
        assert execution.status == SplitExecutionStatus.SUCCESSFUL

    finally:
        db.close()


def test_duplicate_salary_event_does_not_create_duplicate_execution(client):
    db = TestingSessionLocal()

    try:
        make_owner(db)

        event = make_event()

        first, created_first = process(db, event)
        second, created_second = process(db, event)

        assert created_first is True
        assert created_second is False

        assert first.journal_transaction_id == second.journal_transaction_id

        executions = db.scalars(
            select(SplitExecution).where(
                SplitExecution.salary_receipt_transaction_id
                == first.journal_transaction_id
            )
        ).all()

        assert len(executions) == 1
        assert executions[0].execution_type == SplitExecutionType.AUTOMATIC

    finally:
        db.close()


def test_manual_execution_is_idempotent(client):
    db = TestingSessionLocal()

    try:
        user, _ = make_owner(db)

        record, _ = process(db, make_event())

        key = "manual-receipt-123456"

        first = execute_split_for_salary_receipt(
            db,
            receipt_id=record.journal_transaction_id,
            user_id=user.id,
            execution_type=SplitExecutionType.MANUAL,
            idempotency_key=key,
        )
        db.commit()

        second = execute_split_for_salary_receipt(
            db,
            receipt_id=record.journal_transaction_id,
            user_id=user.id,
            execution_type=SplitExecutionType.MANUAL,
            idempotency_key=key,
        )

        assert first.id == second.id
        assert second.execution_type == SplitExecutionType.MANUAL

    finally:
        db.close()


def test_manual_execution_rejects_different_key_for_existing_execution(client):
    db = TestingSessionLocal()

    try:
        user, _ = make_owner(db)

        record, _ = process(db, make_event())

        execute_split_for_salary_receipt(
            db,
            receipt_id=record.journal_transaction_id,
            user_id=user.id,
            execution_type=SplitExecutionType.MANUAL,
            idempotency_key="manual-receipt-123456",
        )
        db.commit()

        with pytest.raises(HTTPException) as error:
            execute_split_for_salary_receipt(
                db,
                receipt_id=record.journal_transaction_id,
                user_id=user.id,
                execution_type=SplitExecutionType.MANUAL,
                idempotency_key="another-manual-key-123",
            )

        assert error.value.status_code == 409

    finally:
        db.close()


def test_failed_automatic_execution_rolls_back_salary_receipt(
    client,
    monkeypatch,
):
    import app.services.incoming_payments as incoming_service

    db = TestingSessionLocal()

    try:
        make_owner(db)

        def fail_execution(*args, **kwargs):
            raise RuntimeError("Simulated split execution failure.")

        monkeypatch.setattr(
            incoming_service,
            "execute_split_for_salary_receipt",
            fail_execution,
        )

        with pytest.raises(RuntimeError):
            process(db, make_event())

        db.rollback()

        assert db.query(JournalTransaction).count() == 0
        assert db.query(IncomingPaymentEvent).count() == 0

    finally:
        db.close()


def test_percentage_allocation_uses_original_salary():
    assert _percentage_minor(
        25_000_000,
        Decimal("10"),
    ) == 2_500_000

    assert _percentage_minor(
        25_000_000,
        Decimal("15.50"),
    ) == 3_875_000


def test_percentage_allocation_rounds_down_to_minor_unit():
    assert _percentage_minor(
        101,
        Decimal("33.3333"),
    ) == 33


def test_fixed_amount_converts_to_minor_units():
    assert _minor_units(Decimal("50000.00")) == 5_000_000
    assert _minor_units(Decimal("1250.50")) == 125_050


def _create_monnify_beneficiary_rule(db, user_id):
    beneficiary = Beneficiary(
        user_id=user_id,
        name="Monnify Test Beneficiary",
        category=BeneficiaryCategory.FAMILY,
        bank_name="Test Bank",
        bank_code="058",
        payout_provider="monnify",
        provider_recipient_code=None,
        provider_recipient_status="not_required",
        account_verified_at=datetime.now(timezone.utc),
        account_number_encrypted="encrypted-test-account",
        account_number_last4="6789",
        account_name="TEST BENEFICIARY",
        narration="Salary split",
        account_validation_status="verified",
        account_name_source="monnify",
    )
    db.add(beneficiary)
    db.flush()
    rule = SplitRule(
        user_id=user_id,
        name="Family support",
        wallet_id=None,
        beneficiary_id=beneficiary.id,
        allocation_type=AllocationType.FIXED,
        allocation_value=Decimal("50000.00"),
        priority=1,
        status=SplitRuleStatus.ACTIVE,
    )
    db.add(rule)
    db.commit()
    return beneficiary, rule


def test_automatic_salary_split_reserves_monnify_beneficiary_payout_atomically(
    client, monkeypatch
):
    import app.services.split_execution as split_execution_service

    monkeypatch.setattr(
        split_execution_service, "payout_dispatch_enabled", lambda config=None: True
    )
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        beneficiary, _ = _create_monnify_beneficiary_rule(db, user.id)

        receipt_event, created = process(db, make_event())
        assert created is True
        assert receipt_event.processing_status == PaymentEventStatus.POSTED

        execution = db.scalar(
            select(SplitExecution).where(
                SplitExecution.salary_receipt_transaction_id
                == receipt_event.journal_transaction_id
            )
        )
        payout = db.scalar(
            select(PayoutTransfer).where(
                PayoutTransfer.beneficiary_id == beneficiary.id
            )
        )
        allocation = db.scalar(
            select(SplitAllocation).where(
                SplitAllocation.split_execution_id == execution.id,
                SplitAllocation.destination_id_snapshot == beneficiary.id,
            )
        )
        dispatch_event = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "payout.dispatch_requested",
                OutboxEvent.aggregate_type == "payout_transfer",
                OutboxEvent.aggregate_id == str(payout.id),
            )
        )

        assert payout is not None
        assert payout.provider == "monnify"
        assert payout.status == PayoutTransferStatus.CREATED
        assert payout.amount_minor == 5_000_000
        assert allocation is not None
        assert allocation.status == SplitAllocationStatus.PENDING
        assert allocation.allocated_minor == 5_000_000
        assert execution.status == SplitExecutionStatus.PENDING
        assert execution.completed_at is None
        assert execution.allocated_minor == 5_000_000
        assert execution.remaining_minor == 20_000_000
        assert dispatch_event is not None
        assert dispatch_event.status.value == "pending"
        assert dispatch_event.payload == {"payout_transfer_id": payout.id}
    finally:
        db.close()


def test_beneficiary_split_is_not_reserved_when_monnify_dispatch_is_disabled(
    client, monkeypatch
):
    import app.services.split_execution as split_execution_service

    monkeypatch.setattr(
        split_execution_service, "payout_dispatch_enabled", lambda config=None: False
    )
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        beneficiary, _ = _create_monnify_beneficiary_rule(db, user.id)

        receipt_event, _ = process(db, make_event())
        execution = db.scalar(
            select(SplitExecution).where(
                SplitExecution.salary_receipt_transaction_id
                == receipt_event.journal_transaction_id
            )
        )
        allocation = db.scalar(
            select(SplitAllocation).where(
                SplitAllocation.split_execution_id == execution.id,
                SplitAllocation.destination_id_snapshot == beneficiary.id,
            )
        )
        assert allocation.status == SplitAllocationStatus.SKIPPED
        assert allocation.skip_reason == "payout_dispatch_disabled"
        assert allocation.allocated_minor == 0
        assert db.query(PayoutTransfer).filter_by(
            beneficiary_id=beneficiary.id
        ).count() == 0
    finally:
        db.close()


def test_legacy_paystack_beneficiary_is_not_reserved_for_monnify_payout(
    client, monkeypatch
):
    import app.services.split_execution as split_execution_service

    monkeypatch.setattr(
        split_execution_service, "payout_dispatch_enabled", lambda config=None: True
    )
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        beneficiary, _ = _create_monnify_beneficiary_rule(db, user.id)
        beneficiary.payout_provider = "paystack"
        beneficiary.provider_recipient_status = "provisioned"
        beneficiary.provider_recipient_code = "RCP_legacy"
        db.commit()

        receipt_event, _ = process(db, make_event())
        execution = db.scalar(
            select(SplitExecution).where(
                SplitExecution.salary_receipt_transaction_id
                == receipt_event.journal_transaction_id
            )
        )
        allocation = db.scalar(
            select(SplitAllocation).where(
                SplitAllocation.split_execution_id == execution.id,
                SplitAllocation.destination_id_snapshot == beneficiary.id,
            )
        )
        assert allocation.status == SplitAllocationStatus.SKIPPED
        assert allocation.skip_reason == "beneficiary_requires_monnify_reverification"
        assert allocation.allocated_minor == 0
        assert db.query(PayoutTransfer).filter_by(
            beneficiary_id=beneficiary.id
        ).count() == 0
    finally:
        db.close()
