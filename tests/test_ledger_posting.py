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
from app.models.salary_account import (
    SalaryAccount,
    SalaryAccountStatus,
)
from app.models.user import User
from app.services.ledger_posting import (
    JournalTransactionNotFoundError,
    JournalTransactionStateError,
    LedgerValidationError,
    post_journal_transaction,
)
from tests.conftest import TestingSessionLocal


@pytest.fixture
def db(client):
    """
    Initialise tables through the existing client fixture.

    Each test receives a separate SQLAlchemy session.
    Changes are rolled back after the test.
    """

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
        first_name="Test",
        last_name="User",
        country_code="NG",
    )

    db.add(user)
    db.flush()

    return user


def create_wallet(db, user, currency_code="NGN", archived=False):
    wallet = Wallet(
        user_id=user.id,
        name="Test Savings Wallet",
        category=WalletCategory.SAVINGS,
        currency_code=currency_code,
        archived_at=(
            datetime.now(timezone.utc) if archived else None
        ),
    )

    db.add(wallet)
    db.flush()

    return wallet


def create_salary_account(
    db,
    user,
    status=SalaryAccountStatus.FAILED,
    currency_code="NGN",
):
    salary_account = SalaryAccount(
        user_id=user.id,
        status=status,
        currency_code=currency_code,
    )

    db.add(salary_account)
    db.flush()

    return salary_account


def create_ledger_account(
    db,
    *,
    account_type,
    scope,
    normal_balance,
    user_id=None,
    wallet_id=None,
    salary_account_id=None,
    currency_code="NGN",
    status=LedgerAccountStatus.ACTIVE,
):
    account = LedgerAccount(
        account_code=f"ACC-{uuid4().hex[:20]}",
        name=f"Test {account_type.value} account",
        scope=scope,
        account_type=account_type,
        normal_balance=normal_balance,
        currency_code=currency_code,
        user_id=user_id,
        wallet_id=wallet_id,
        salary_account_id=salary_account_id,
        status=status,
    )

    db.add(account)
    db.flush()

    return account


def create_journal_transaction(
    db,
    user,
    status=JournalTransactionStatus.PENDING,
    currency_code="NGN",
):
    unique = uuid4().hex

    transaction = JournalTransaction(
        transaction_reference=f"TXN-{unique}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=status,
        currency_code=currency_code,
        description="Ledger posting test",
        idempotency_scope=f"test-{unique}",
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


def create_wallet_and_platform_accounts(db, user):
    wallet = create_wallet(db, user)

    wallet_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        wallet_id=wallet.id,
    )

    platform_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.SUSPENSE,
        scope=LedgerAccountScope.PLATFORM,
        normal_balance=LedgerNormalBalance.DEBIT,
    )

    return wallet, wallet_account, platform_account


def add_entry(
    db,
    transaction,
    account,
    *,
    line_number,
    direction,
    amount_minor,
    currency_code="NGN",
):
    entry = LedgerEntry(
        journal_transaction_id=transaction.id,
        ledger_account_id=account.id,
        line_number=line_number,
        direction=direction,
        amount_minor=amount_minor,
        currency_code=currency_code,
    )

    db.add(entry)
    db.flush()

    return entry


def create_balanced_entries(
    db,
    transaction,
    debit_account,
    credit_account,
    amount_minor=10000,
):
    add_entry(
        db,
        transaction,
        debit_account,
        line_number=1,
        direction=LedgerEntryDirection.DEBIT,
        amount_minor=amount_minor,
    )

    add_entry(
        db,
        transaction,
        credit_account,
        line_number=2,
        direction=LedgerEntryDirection.CREDIT,
        amount_minor=amount_minor,
    )


def test_balanced_journal_transaction_can_be_posted(db):
    user = create_user(db)

    _, wallet_account, platform_account = (
        create_wallet_and_platform_accounts(db, user)
    )

    transaction = create_journal_transaction(db, user)

    create_balanced_entries(
        db,
        transaction,
        wallet_account,
        platform_account,
    )

    posted = post_journal_transaction(db, transaction.id)

    assert posted.status == JournalTransactionStatus.POSTED
    assert posted.posted_at is not None

    entries = (
        db.query(LedgerEntry)
        .filter(
            LedgerEntry.journal_transaction_id == transaction.id
        )
        .all()
    )

    assert len(entries) == 2


def test_unbalanced_journal_transaction_is_rejected(db):
    user = create_user(db)

    _, wallet_account, platform_account = (
        create_wallet_and_platform_accounts(db, user)
    )

    transaction = create_journal_transaction(db, user)

    add_entry(
        db,
        transaction,
        wallet_account,
        line_number=1,
        direction=LedgerEntryDirection.DEBIT,
        amount_minor=10000,
    )

    add_entry(
        db,
        transaction,
        platform_account,
        line_number=2,
        direction=LedgerEntryDirection.CREDIT,
        amount_minor=5000,
    )

    with pytest.raises(LedgerValidationError, match="not balanced"):
        post_journal_transaction(db, transaction.id)

    assert transaction.status == JournalTransactionStatus.PENDING
    assert transaction.posted_at is None


def test_transaction_with_fewer_than_two_entries_is_rejected(db):
    user = create_user(db)

    _, wallet_account, _ = create_wallet_and_platform_accounts(db, user)

    transaction = create_journal_transaction(db, user)

    add_entry(
        db,
        transaction,
        wallet_account,
        line_number=1,
        direction=LedgerEntryDirection.DEBIT,
        amount_minor=10000,
    )

    with pytest.raises(
        LedgerValidationError,
        match="at least two",
    ):
        post_journal_transaction(db, transaction.id)


def test_entry_currency_must_match_transaction_currency(db):
    user = create_user(db)

    _, wallet_account, platform_account = (
        create_wallet_and_platform_accounts(db, user)
    )

    transaction = create_journal_transaction(db, user)

    add_entry(
        db,
        transaction,
        wallet_account,
        line_number=1,
        direction=LedgerEntryDirection.DEBIT,
        amount_minor=10000,
        currency_code="USD",
    )

    add_entry(
        db,
        transaction,
        platform_account,
        line_number=2,
        direction=LedgerEntryDirection.CREDIT,
        amount_minor=10000,
    )

    with pytest.raises(
        LedgerValidationError,
        match="currency does not match",
    ):
        post_journal_transaction(db, transaction.id)


def test_inactive_ledger_account_cannot_be_posted(db):
    user = create_user(db)

    _, wallet_account, platform_account = (
        create_wallet_and_platform_accounts(db, user)
    )

    platform_account.status = LedgerAccountStatus.CLOSED

    transaction = create_journal_transaction(db, user)

    create_balanced_entries(
        db,
        transaction,
        wallet_account,
        platform_account,
    )

    with pytest.raises(
        LedgerValidationError,
        match="not active",
    ):
        post_journal_transaction(db, transaction.id)


def test_ledger_account_from_another_user_is_rejected(db):
    user_one = create_user(db)
    user_two = create_user(db)

    _, _, _ = create_wallet_and_platform_accounts(db, user_one)

    other_wallet = create_wallet(db, user_two)

    other_user_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user_two.id,
        wallet_id=other_wallet.id,
    )

    platform_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.SUSPENSE,
        scope=LedgerAccountScope.PLATFORM,
        normal_balance=LedgerNormalBalance.DEBIT,
    )

    transaction = create_journal_transaction(db, user_one)

    create_balanced_entries(
        db,
        transaction,
        other_user_account,
        platform_account,
    )

    with pytest.raises(
        LedgerValidationError,
        match="does not belong",
    ):
        post_journal_transaction(db, transaction.id)


def test_archived_wallet_cannot_be_posted(db):
    user = create_user(db)

    archived_wallet = create_wallet(
        db,
        user,
        archived=True,
    )

    wallet_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        wallet_id=archived_wallet.id,
    )

    platform_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.SUSPENSE,
        scope=LedgerAccountScope.PLATFORM,
        normal_balance=LedgerNormalBalance.DEBIT,
    )

    transaction = create_journal_transaction(db, user)

    create_balanced_entries(
        db,
        transaction,
        wallet_account,
        platform_account,
    )

    with pytest.raises(
        LedgerValidationError,
        match="archived",
    ):
        post_journal_transaction(db, transaction.id)


def test_wallet_currency_must_match_ledger_account_currency(db):
    user = create_user(db)

    wallet = create_wallet(
        db,
        user,
        currency_code="USD",
    )

    wallet_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        wallet_id=wallet.id,
        currency_code="NGN",
    )

    platform_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.SUSPENSE,
        scope=LedgerAccountScope.PLATFORM,
        normal_balance=LedgerNormalBalance.DEBIT,
    )

    transaction = create_journal_transaction(db, user)

    create_balanced_entries(
        db,
        transaction,
        wallet_account,
        platform_account,
    )

    with pytest.raises(
        LedgerValidationError,
        match="different currency",
    ):
        post_journal_transaction(db, transaction.id)


def test_inactive_salary_account_cannot_be_posted(db):
    user = create_user(db)

    salary_account = create_salary_account(
        db,
        user,
        status=SalaryAccountStatus.FAILED,
    )

    salary_ledger_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_SALARY,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        salary_account_id=salary_account.id,
    )

    platform_account = create_ledger_account(
        db,
        account_type=LedgerAccountType.SUSPENSE,
        scope=LedgerAccountScope.PLATFORM,
        normal_balance=LedgerNormalBalance.DEBIT,
    )

    transaction = create_journal_transaction(db, user)

    create_balanced_entries(
        db,
        transaction,
        salary_ledger_account,
        platform_account,
    )

    with pytest.raises(
        LedgerValidationError,
        match="not active",
    ):
        post_journal_transaction(db, transaction.id)


def test_already_posted_transaction_is_idempotent(db):
    user = create_user(db)

    transaction = create_journal_transaction(
        db,
        user,
        status=JournalTransactionStatus.POSTED,
    )

    original_posted_at = transaction.posted_at

    result = post_journal_transaction(db, transaction.id)

    assert result.id == transaction.id
    assert result.status == JournalTransactionStatus.POSTED
    assert result.posted_at is not None

    # SQLite removes timezone information when persisting
    # DateTime(timezone=True) values. Compare timestamps
    # without timezone metadata for this SQLite test.
    assert (
        result.posted_at.replace(tzinfo=None)
        == original_posted_at.replace(tzinfo=None)
    )

    assert (
        db.query(LedgerEntry)
        .filter(
            LedgerEntry.journal_transaction_id == transaction.id
        )
        .count()
        == 0
    )


def test_failed_transaction_cannot_be_posted(db):
    user = create_user(db)

    transaction = create_journal_transaction(
        db,
        user,
        status=JournalTransactionStatus.FAILED,
    )

    with pytest.raises(JournalTransactionStateError):
        post_journal_transaction(db, transaction.id)


def test_missing_transaction_raises_not_found(db):
    with pytest.raises(JournalTransactionNotFoundError):
        post_journal_transaction(db, 999999999)