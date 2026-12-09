from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.models.destinations import Wallet, WalletCategory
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
from app.models.user import User
from app.services.ledger_posting import (
    JournalTransactionNotFoundError,
    JournalTransactionStateError,
    LedgerValidationError,
    post_journal_transaction,
)
from app.services.ledger_reversals import (
    JournalAlreadyReversedError,
    reverse_journal_transaction,
)
from tests.conftest import TestingSessionLocal


@pytest.fixture
def db(client):
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def create_user(db):
    unique = uuid4().hex
    user = User(
        email=f"{unique}@example.com",
        password_hash="test-password-hash",
        first_name="Reversal",
        last_name="Test",
        country_code="NG",
    )
    db.add(user)
    db.flush()
    return user


def create_wallet(db, user, archived=False):
    wallet = Wallet(
        user_id=user.id,
        name="Reversal Test Wallet",
        category=WalletCategory.SAVINGS,
        currency_code="NGN",
    )

    if archived:
        wallet.archived_at = datetime.now(timezone.utc)

    db.add(wallet)
    db.flush()
    return wallet


def create_account(
    db,
    *,
    account_type,
    scope,
    normal_balance,
    user_id=None,
    wallet_id=None,
    status=LedgerAccountStatus.ACTIVE,
):
    account = LedgerAccount(
        account_code=f"REV-{uuid4().hex[:20]}",
        name="Reversal Test Account",
        scope=scope,
        account_type=account_type,
        normal_balance=normal_balance,
        currency_code="NGN",
        user_id=user_id,
        wallet_id=wallet_id,
        status=status,
    )
    db.add(account)
    db.flush()
    return account


def create_posted_transaction(db, user):
    unique = uuid4().hex
    transaction = JournalTransaction(
        transaction_reference=f"REV-ORIGINAL-{unique}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=JournalTransactionStatus.POSTED,
        currency_code="NGN",
        idempotency_scope=f"reversal-original-{unique}",
        idempotency_key=unique,
        user_id=user.id,
        posted_at=datetime.now(timezone.utc),
    )
    db.add(transaction)
    db.flush()
    return transaction


def create_transaction(db, user, status):
    unique = uuid4().hex
    transaction = JournalTransaction(
        transaction_reference=f"REV-STATE-{unique}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=status,
        currency_code="NGN",
        idempotency_scope=f"reversal-state-{unique}",
        idempotency_key=unique,
        user_id=user.id,
        posted_at=(
            datetime.now(timezone.utc)
            if status == JournalTransactionStatus.POSTED
            else None
        ),
    )
    db.add(transaction)
    db.flush()
    return transaction


def add_entry(
    db,
    transaction,
    account,
    *,
    line_number,
    direction,
    amount_minor,
):
    entry = LedgerEntry(
        journal_transaction_id=transaction.id,
        ledger_account_id=account.id,
        line_number=line_number,
        direction=direction,
        amount_minor=amount_minor,
        currency_code="NGN",
    )
    db.add(entry)
    db.flush()
    return entry


def create_original_transaction_with_entries(db, user):
    wallet = create_wallet(db, user)

    wallet_account = create_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        wallet_id=wallet.id,
    )

    platform_account = create_account(
        db,
        account_type=LedgerAccountType.SUSPENSE,
        scope=LedgerAccountScope.PLATFORM,
        normal_balance=LedgerNormalBalance.DEBIT,
    )

    original = create_posted_transaction(db, user)

    add_entry(
        db,
        original,
        wallet_account,
        line_number=1,
        direction=LedgerEntryDirection.DEBIT,
        amount_minor=15000,
    )

    add_entry(
        db,
        original,
        platform_account,
        line_number=2,
        direction=LedgerEntryDirection.CREDIT,
        amount_minor=15000,
    )

    return original, wallet, wallet_account, platform_account


def reverse(db, original, key="reverse-request-001"):
    return reverse_journal_transaction(
        db,
        original.id,
        idempotency_scope=f"test-reversal-{original.id}",
        idempotency_key=key,
    )


def test_reversal_creates_opposite_entries_and_posts(db):
    user = create_user(db)
    original, _, wallet_account, platform_account = (
        create_original_transaction_with_entries(db, user)
    )

    original_posted_at = original.posted_at
    reversal = reverse(db, original)

    assert reversal.status == JournalTransactionStatus.POSTED
    assert reversal.transaction_type == JournalTransactionType.REVERSAL
    assert reversal.reversal_of_id == original.id
    assert reversal.user_id == original.user_id
    assert reversal.currency_code == original.currency_code
    assert reversal.posted_at is not None

    reversal_entries = (
        db.query(LedgerEntry)
        .filter(LedgerEntry.journal_transaction_id == reversal.id)
        .order_by(LedgerEntry.line_number)
        .all()
    )

    assert len(reversal_entries) == 2

    assert reversal_entries[0].ledger_account_id == wallet_account.id
    assert reversal_entries[0].direction == LedgerEntryDirection.CREDIT
    assert reversal_entries[0].amount_minor == 15000

    assert reversal_entries[1].ledger_account_id == platform_account.id
    assert reversal_entries[1].direction == LedgerEntryDirection.DEBIT
    assert reversal_entries[1].amount_minor == 15000

    assert original.status == JournalTransactionStatus.POSTED
    assert original.posted_at.replace(tzinfo=None) == original_posted_at.replace(
    tzinfo=None
    )
    assert original.reversal_of_id is None

    db.commit()


def test_same_reversal_idempotency_request_returns_existing_reversal(db):
    user = create_user(db)
    original, _, _, _ = create_original_transaction_with_entries(db, user)

    first = reverse(db, original, key="same-reversal-key")
    db.flush()

    second = reverse(db, original, key="same-reversal-key")

    assert second.id == first.id
    assert second.status == JournalTransactionStatus.POSTED

    reversal_count = (
        db.query(JournalTransaction)
        .filter(JournalTransaction.reversal_of_id == original.id)
        .count()
    )
    assert reversal_count == 1

    db.commit()


def test_different_request_cannot_reverse_original_twice(db):
    user = create_user(db)
    original, _, _, _ = create_original_transaction_with_entries(db, user)

    reverse(db, original, key="first-reversal-key")
    db.flush()

    with pytest.raises(JournalAlreadyReversedError):
        reverse(db, original, key="second-reversal-key")

    db.rollback()


@pytest.mark.parametrize(
    "status",
    [
        JournalTransactionStatus.PENDING,
        JournalTransactionStatus.FAILED,
    ],
)
def test_non_posted_transaction_cannot_be_reversed(db, status):
    user = create_user(db)
    transaction = create_transaction(db, user, status)

    with pytest.raises(JournalTransactionStateError):
        reverse(db, transaction)

    db.rollback()


def test_reversal_transaction_cannot_itself_be_reversed(db):
    user = create_user(db)
    original, _, _, _ = create_original_transaction_with_entries(db, user)

    reversal = reverse(db, original)
    db.flush()

    with pytest.raises(JournalTransactionStateError):
        reverse(db, reversal, key="reverse-the-reversal")

    db.rollback()


def test_archived_wallet_can_be_reversed(db):
    user = create_user(db)
    original, wallet, _, _ = create_original_transaction_with_entries(
        db, user
    )

    wallet.archived_at = datetime.now(timezone.utc)
    db.flush()

    reversal = reverse(db, original)

    assert reversal.status == JournalTransactionStatus.POSTED
    db.commit()


def test_closed_ledger_account_can_be_reversed(db):
    user = create_user(db)
    original, _, wallet_account, _ = (
        create_original_transaction_with_entries(db, user)
    )

    wallet_account.status = LedgerAccountStatus.CLOSED
    db.flush()

    reversal = reverse(db, original)

    assert reversal.status == JournalTransactionStatus.POSTED
    db.commit()


def test_reversal_of_missing_transaction_raises_not_found(db):
    with pytest.raises(JournalTransactionNotFoundError):
        reverse_journal_transaction(
            db,
            999999999,
            idempotency_scope="missing-original",
            idempotency_key="missing-original-key",
        )


def test_failed_reversal_does_not_leave_partial_records_after_rollback(db):
    user = create_user(db)
    original, _, wallet_account, platform_account = (
        create_original_transaction_with_entries(db, user)
    )

    # Corrupt the original entry data to simulate an integrity
    # failure discovered while validating the reversal.
    original_entry = (
        db.query(LedgerEntry)
        .filter(
            LedgerEntry.journal_transaction_id == original.id,
            LedgerEntry.line_number == 1,
        )
        .one()
    )
    original_entry.currency_code = "USD"
    db.flush()

    with pytest.raises(LedgerValidationError):
        reverse(db, original, key="rollback-reversal")

    # The reversal service does not commit. The caller must roll back
    # the failed unit of work.
    db.rollback()

    reversal_count = (
        db.query(JournalTransaction)
        .filter(JournalTransaction.reversal_of_id == original.id)
        .count()
    )

    assert reversal_count == 0