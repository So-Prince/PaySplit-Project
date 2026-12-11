import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import (
    LedgerAccount,
    LedgerAccountScope,
    LedgerAccountStatus,
    LedgerAccountType,
    LedgerNormalBalance,
)
from tests.conftest import TestingSessionLocal


def unique_value(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def create_journal_transaction(**overrides) -> JournalTransaction:
    values = {
        "transaction_reference": unique_value("txn"),
        "transaction_type": JournalTransactionType.ADJUSTMENT,
        "status": JournalTransactionStatus.PENDING,
        "currency_code": "NGN",
        "idempotency_scope": unique_value("scope"),
        "idempotency_key": unique_value("key"),
    }

    values.update(overrides)

    return JournalTransaction(**values)


def create_platform_ledger_account(db) -> LedgerAccount:
    account = LedgerAccount(
        account_code=unique_value("account"),
        name="Test Suspense Account",
        scope=LedgerAccountScope.PLATFORM,
        account_type=LedgerAccountType.SUSPENSE,
        normal_balance=LedgerNormalBalance.DEBIT,
        currency_code="NGN",
        status=LedgerAccountStatus.ACTIVE,
    )

    db.add(account)
    db.flush()

    return account


def test_journal_transaction_can_be_created(client):
    db = TestingSessionLocal()

    try:
        transaction = create_journal_transaction()

        db.add(transaction)
        db.commit()

        saved = db.get(JournalTransaction, transaction.id)

        assert saved is not None
        assert saved.status == JournalTransactionStatus.PENDING
        assert saved.currency_code == "NGN"
        assert saved.posted_at is None

    finally:
        db.close()


def test_transaction_reference_must_be_unique(client):
    db = TestingSessionLocal()

    try:
        reference = unique_value("duplicate-reference")

        first = create_journal_transaction(
            transaction_reference=reference,
        )
        second = create_journal_transaction(
            transaction_reference=reference,
        )

        db.add_all([first, second])

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_idempotency_key_must_be_unique_within_scope(client):
    db = TestingSessionLocal()

    try:
        scope = unique_value("idempotency-scope")
        key = unique_value("idempotency-key")

        first = create_journal_transaction(
            idempotency_scope=scope,
            idempotency_key=key,
        )
        second = create_journal_transaction(
            idempotency_scope=scope,
            idempotency_key=key,
        )

        db.add_all([first, second])

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_same_idempotency_key_can_be_used_in_different_scopes(client):
    db = TestingSessionLocal()

    try:
        key = unique_value("shared-key")

        first = create_journal_transaction(
            idempotency_scope=unique_value("scope-a"),
            idempotency_key=key,
        )
        second = create_journal_transaction(
            idempotency_scope=unique_value("scope-b"),
            idempotency_key=key,
        )

        db.add_all([first, second])
        db.commit()

        assert first.id is not None
        assert second.id is not None

    finally:
        db.close()


def test_source_system_and_reference_must_be_provided_together(client):
    db = TestingSessionLocal()

    try:
        transaction = create_journal_transaction(
            source_system="test_provider",
            source_reference=None,
        )

        db.add(transaction)

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_reversal_must_have_reversal_transaction_type(client):
    db = TestingSessionLocal()

    try:
        transaction = create_journal_transaction(
            transaction_type=JournalTransactionType.ADJUSTMENT,
            reversal_of_id=999999,
        )

        db.add(transaction)

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_posted_transaction_requires_posted_timestamp(client):
    db = TestingSessionLocal()

    try:
        transaction = create_journal_transaction(
            status=JournalTransactionStatus.POSTED,
            posted_at=None,
        )

        db.add(transaction)

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


@pytest.mark.parametrize("amount", [0, -1])
def test_ledger_entry_rejects_non_positive_amount(client, amount):
    db = TestingSessionLocal()

    try:
        transaction = create_journal_transaction()
        db.add(transaction)
        db.flush()

        account = create_platform_ledger_account(db)

        entry = LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=amount,
            currency_code="NGN",
        )

        db.add(entry)

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_ledger_entry_requires_positive_line_number(client):
    db = TestingSessionLocal()

    try:
        transaction = create_journal_transaction()
        db.add(transaction)
        db.flush()

        account = create_platform_ledger_account(db)

        entry = LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=0,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=10000,
            currency_code="NGN",
        )

        db.add(entry)

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_line_number_must_be_unique_within_transaction(client):
    db = TestingSessionLocal()

    try:
        transaction = create_journal_transaction()
        db.add(transaction)
        db.flush()

        account = create_platform_ledger_account(db)

        first_entry = LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=10000,
            currency_code="NGN",
        )

        second_entry = LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=1,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=10000,
            currency_code="NGN",
        )

        db.add_all([first_entry, second_entry])

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_ledger_entry_can_be_created_with_valid_values(client):
    db = TestingSessionLocal()

    try:
        transaction = create_journal_transaction()
        db.add(transaction)
        db.flush()

        account = create_platform_ledger_account(db)

        entry = LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=250000,
            currency_code="NGN",
        )

        db.add(entry)
        db.commit()

        saved = db.get(LedgerEntry, entry.id)

        assert saved is not None
        assert saved.amount_minor == 250000
        assert saved.direction == LedgerEntryDirection.DEBIT
        assert saved.currency_code == "NGN"

    finally:
        db.close()
