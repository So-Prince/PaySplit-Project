# ```python
import os
import uuid

import pytest

from sqlalchemy import inspect, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.database import engine
from app.models.user import User
from app.models.destinations import Wallet
from app.models.ledger import (
    LedgerAccount,
    LedgerAccountScope,
    LedgerAccountStatus,
    LedgerAccountType,
    LedgerNormalBalance,
)
from app.models.journal import (
    JournalTransaction,
    JournalTransactionType,
    JournalTransactionStatus,
    LedgerEntry,
    LedgerEntryDirection,
)


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
    reason="PostgreSQL integration tests are opt-in.",
)


@pytest.fixture
def db():
    """
    Use the configured PostgreSQL database inside an outer transaction.

    Session commits are isolated by savepoints. The outer transaction
    is rolled back after each test, so test records are not retained.
    """

    if engine.dialect.name != "postgresql":
        pytest.skip("These tests require PostgreSQL.")

    if os.getenv("PAYSLIT_TEST_DB_CONFIRMATION") != (
        "I_CONFIRM_NON_PRODUCTION"
    ):
        pytest.skip(
            "Set PAYSLIT_TEST_DB_CONFIRMATION only after confirming "
            "the configured database is non-production."
        )

    connection = engine.connect()
    outer_transaction = connection.begin()

    session = Session(
        bind=connection,
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    try:
        required_tables = {
            "users",
            "wallets",
            "ledger_accounts",
            "journal_transactions",
            "ledger_entries",
        }

        existing_tables = set(
            inspect(connection).get_table_names()
        )

        missing_tables = required_tables - existing_tables

        if missing_tables:
            pytest.fail(
                f"Missing database tables: {sorted(missing_tables)}"
            )

        yield session

    finally:
        session.close()

        if outer_transaction.is_active:
            outer_transaction.rollback()

        connection.close()


def unique_value():
    return uuid.uuid4().hex


def create_user(db):
    user = User(
        email=f"ledger-test-{unique_value()}@example.invalid",
        password_hash="integration-test-not-a-real-password",
        first_name="Ledger",
        last_name="Test",
        is_email_verified=True,
        is_active=True,
    )

    db.add(user)
    db.flush()

    return user


def create_platform_account(db, account_type, normal_balance):
    account = LedgerAccount(
        account_code=f"TEST-{unique_value()}",
        name="Integration Test Account",
        scope=LedgerAccountScope.PLATFORM,
        account_type=account_type,
        normal_balance=normal_balance,
        currency_code="NGN",
        status=LedgerAccountStatus.ACTIVE,
    )

    db.add(account)
    db.flush()

    return account


def create_journal(db, user_id=None, transaction_type=None):
    transaction = JournalTransaction(
        transaction_reference=f"TEST-{unique_value()}",
        transaction_type=(
            transaction_type or JournalTransactionType.ADJUSTMENT
        ),
        status=JournalTransactionStatus.PENDING,
        currency_code="NGN",
        description="PostgreSQL trigger integration test",
        idempotency_scope=f"test-{unique_value()}",
        idempotency_key=unique_value(),
        user_id=user_id,
    )

    db.add(transaction)
    db.flush()

    return transaction


def create_entry(
    db,
    transaction,
    account,
    direction,
    amount=10000,
    line_number=1,
):
    entry = LedgerEntry(
        journal_transaction_id=transaction.id,
        ledger_account_id=account.id,
        line_number=line_number,
        direction=direction,
        amount_minor=amount,
        currency_code="NGN",
    )

    db.add(entry)
    db.flush()

    return entry


def post_transaction(db, transaction):
    db.execute(
        update(JournalTransaction)
        .where(JournalTransaction.id == transaction.id)
        .values(
            status=JournalTransactionStatus.POSTED,
            posted_at=__import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ),
        )
    )

    db.flush()


def test_posting_balanced_journal_succeeds(db):
    debit_account = create_platform_account(
        db,
        LedgerAccountType.SETTLEMENT_CASH,
        LedgerNormalBalance.DEBIT,
    )

    credit_account = create_platform_account(
        db,
        LedgerAccountType.PROVIDER_CLEARING,
        LedgerNormalBalance.CREDIT,
    )

    transaction = create_journal(db)

    create_entry(
        db,
        transaction,
        debit_account,
        LedgerEntryDirection.DEBIT,
        line_number=1,
    )

    create_entry(
        db,
        transaction,
        credit_account,
        LedgerEntryDirection.CREDIT,
        line_number=2,
    )

    post_transaction(db, transaction)

    db.refresh(transaction)

    assert transaction.status == JournalTransactionStatus.POSTED
    assert transaction.posted_at is not None


@pytest.mark.parametrize(
    "entry_count,debit_amount,credit_amount",
    [
        (2, 10000, 9000),
        (1, 10000, 0),
    ],
)
def test_posting_invalid_journal_is_rejected(
    db,
    entry_count,
    debit_amount,
    credit_amount,
):
    debit_account = create_platform_account(
        db,
        LedgerAccountType.SETTLEMENT_CASH,
        LedgerNormalBalance.DEBIT,
    )

    credit_account = create_platform_account(
        db,
        LedgerAccountType.PROVIDER_CLEARING,
        LedgerNormalBalance.CREDIT,
    )

    transaction = create_journal(db)

    create_entry(
        db,
        transaction,
        debit_account,
        LedgerEntryDirection.DEBIT,
        amount=debit_amount,
        line_number=1,
    )

    if entry_count == 2:
        create_entry(
            db,
            transaction,
            credit_account,
            LedgerEntryDirection.CREDIT,
            amount=credit_amount,
            line_number=2,
        )

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            post_transaction(db, transaction)


def test_posted_journal_cannot_be_modified(db):
    debit_account = create_platform_account(
        db,
        LedgerAccountType.SETTLEMENT_CASH,
        LedgerNormalBalance.DEBIT,
    )

    credit_account = create_platform_account(
        db,
        LedgerAccountType.PROVIDER_CLEARING,
        LedgerNormalBalance.CREDIT,
    )

    transaction = create_journal(db)

    create_entry(
        db,
        transaction,
        debit_account,
        LedgerEntryDirection.DEBIT,
        line_number=1,
    )

    create_entry(
        db,
        transaction,
        credit_account,
        LedgerEntryDirection.CREDIT,
        line_number=2,
    )

    post_transaction(db, transaction)

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(
                update(JournalTransaction)
                .where(JournalTransaction.id == transaction.id)
                .values(description="Attempted modification")
            )
            db.flush()


def test_posted_journal_cannot_be_deleted(db):
    debit_account = create_platform_account(
        db,
        LedgerAccountType.SETTLEMENT_CASH,
        LedgerNormalBalance.DEBIT,
    )

    credit_account = create_platform_account(
        db,
        LedgerAccountType.PROVIDER_CLEARING,
        LedgerNormalBalance.CREDIT,
    )

    transaction = create_journal(db)

    create_entry(
        db,
        transaction,
        debit_account,
        LedgerEntryDirection.DEBIT,
        line_number=1,
    )

    create_entry(
        db,
        transaction,
        credit_account,
        LedgerEntryDirection.CREDIT,
        line_number=2,
    )

    post_transaction(db, transaction)

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.delete(transaction)
            db.flush()


def test_entries_cannot_be_added_after_posting(db):
    debit_account = create_platform_account(
        db,
        LedgerAccountType.SETTLEMENT_CASH,
        LedgerNormalBalance.DEBIT,
    )

    credit_account = create_platform_account(
        db,
        LedgerAccountType.PROVIDER_CLEARING,
        LedgerNormalBalance.CREDIT,
    )

    transaction = create_journal(db)

    create_entry(
        db,
        transaction,
        debit_account,
        LedgerEntryDirection.DEBIT,
        line_number=1,
    )

    create_entry(
        db,
        transaction,
        credit_account,
        LedgerEntryDirection.CREDIT,
        line_number=2,
    )

    post_transaction(db, transaction)

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            create_entry(
                db,
                transaction,
                debit_account,
                LedgerEntryDirection.DEBIT,
                line_number=3,
            )


def test_ledger_account_identity_cannot_change_after_entry_exists(db):
    debit_account = create_platform_account(
        db,
        LedgerAccountType.SETTLEMENT_CASH,
        LedgerNormalBalance.DEBIT,
    )

    credit_account = create_platform_account(
        db,
        LedgerAccountType.PROVIDER_CLEARING,
        LedgerNormalBalance.CREDIT,
    )

    transaction = create_journal(db)

    create_entry(
        db,
        transaction,
        debit_account,
        LedgerEntryDirection.DEBIT,
        line_number=1,
    )

    create_entry(
        db,
        transaction,
        credit_account,
        LedgerEntryDirection.CREDIT,
        line_number=2,
    )

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(
                update(LedgerAccount)
                .where(LedgerAccount.id == debit_account.id)
                .values(currency_code="USD")
            )
            db.flush()


def test_user_ledger_account_cannot_be_used_by_another_user(db):
    owner = create_user(db)
    another_user = create_user(db)

    wallet = Wallet(
        user_id=owner.id,
        name="Integration Test Wallet",
        category="savings",
        currency_code="NGN",
    )

    db.add(wallet)
    db.flush()

    user_account = LedgerAccount(
        account_code=f"TEST-USER-{unique_value()}",
        name="User Wallet Ledger",
        scope=LedgerAccountScope.USER,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        normal_balance=LedgerNormalBalance.CREDIT,
        currency_code="NGN",
        user_id=owner.id,
        wallet_id=wallet.id,
        status=LedgerAccountStatus.ACTIVE,
    )

    db.add(user_account)
    db.flush()

    transaction = create_journal(db, user_id=another_user.id)

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            create_entry(
                db,
                transaction,
                user_account,
                LedgerEntryDirection.DEBIT,
                line_number=1,
            )


def test_failed_journal_cannot_be_modified(db):
    transaction = create_journal(db)

    transaction.status = JournalTransactionStatus.FAILED
    db.flush()

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(
                update(JournalTransaction)
                .where(JournalTransaction.id == transaction.id)
                .values(description="Attempted change")
            )
            db.flush()
