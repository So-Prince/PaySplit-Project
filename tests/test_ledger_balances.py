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
from app.services.ledger_balances import (
    LedgerAccountAccessError,
    LedgerAccountNotFoundError,
    get_ledger_account_balance,
    get_user_ledger_account_balances,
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
        first_name="Balance",
        last_name="Test",
        country_code="NG",
    )
    db.add(user)
    db.flush()
    return user


def create_wallet(db, user):
    wallet = Wallet(
        user_id=user.id,
        name="Balance Test Wallet",
        category=WalletCategory.SAVINGS,
        currency_code="NGN",
    )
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
        account_code=f"BAL-{uuid4().hex[:20]}",
        name="Balance Test Account",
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


def create_transaction(db, user, status):
    unique = uuid4().hex
    transaction = JournalTransaction(
        transaction_reference=f"BAL-TXN-{unique}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=status,
        currency_code="NGN",
        idempotency_scope=f"balance-test-{unique}",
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


def test_credit_normal_account_balance_is_credits_minus_debits(db):
    user = create_user(db)
    wallet = create_wallet(db, user)

    account = create_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        wallet_id=wallet.id,
    )

    transaction = create_transaction(
        db, user, JournalTransactionStatus.POSTED
    )

    add_entry(
        db, transaction, account,
        line_number=1,
        direction=LedgerEntryDirection.CREDIT,
        amount_minor=10000,
    )
    add_entry(
        db, transaction, account,
        line_number=2,
        direction=LedgerEntryDirection.DEBIT,
        amount_minor=2500,
    )

    result = get_ledger_account_balance(
        db, account.id, user_id=user.id
    )

    assert result.total_credits_minor == 10000
    assert result.total_debits_minor == 2500
    assert result.balance_minor == 7500
    assert result.currency_code == "NGN"


def test_debit_normal_account_balance_is_debits_minus_credits(db):
    user = create_user(db)

    account = create_account(
        db,
        account_type=LedgerAccountType.SUSPENSE,
        scope=LedgerAccountScope.PLATFORM,
        normal_balance=LedgerNormalBalance.DEBIT,
    )

    transaction = create_transaction(
        db, user, JournalTransactionStatus.POSTED
    )

    add_entry(
        db, transaction, account,
        line_number=1,
        direction=LedgerEntryDirection.DEBIT,
        amount_minor=10000,
    )
    add_entry(
        db, transaction, account,
        line_number=2,
        direction=LedgerEntryDirection.CREDIT,
        amount_minor=2500,
    )

    result = get_ledger_account_balance(db, account.id)

    assert result.total_debits_minor == 10000
    assert result.total_credits_minor == 2500
    assert result.balance_minor == 7500


def test_pending_and_failed_transactions_are_excluded(db):
    user = create_user(db)
    wallet = create_wallet(db, user)

    account = create_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        wallet_id=wallet.id,
    )

    posted = create_transaction(
        db, user, JournalTransactionStatus.POSTED
    )
    pending = create_transaction(
        db, user, JournalTransactionStatus.PENDING
    )
    failed = create_transaction(
        db, user, JournalTransactionStatus.FAILED
    )

    for transaction, amount in (
        (posted, 10000),
        (pending, 20000),
        (failed, 30000),
    ):
        add_entry(
            db, transaction, account,
            line_number=1,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount,
        )

    result = get_ledger_account_balance(
        db, account.id, user_id=user.id
    )

    assert result.total_credits_minor == 10000
    assert result.total_debits_minor == 0
    assert result.balance_minor == 10000


def test_account_without_posted_entries_has_zero_balance(db):
    user = create_user(db)
    wallet = create_wallet(db, user)

    account = create_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        wallet_id=wallet.id,
    )

    result = get_ledger_account_balance(
        db, account.id, user_id=user.id
    )

    assert result.total_debits_minor == 0
    assert result.total_credits_minor == 0
    assert result.balance_minor == 0


def test_user_cannot_read_another_users_ledger_account(db):
    owner = create_user(db)
    another_user = create_user(db)
    wallet = create_wallet(db, owner)

    account = create_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=owner.id,
        wallet_id=wallet.id,
    )

    with pytest.raises(LedgerAccountAccessError):
        get_ledger_account_balance(
            db, account.id, user_id=another_user.id
        )


def test_user_balance_list_contains_only_their_accounts(db):
    user_one = create_user(db)
    user_two = create_user(db)

    wallet_one = create_wallet(db, user_one)
    wallet_two = create_wallet(db, user_two)

    account_one = create_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user_one.id,
        wallet_id=wallet_one.id,
    )

    create_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user_two.id,
        wallet_id=wallet_two.id,
    )

    results = get_user_ledger_account_balances(db, user_one.id)

    assert len(results) == 1
    assert results[0].account_id == account_one.id
    assert results[0].balance_minor == 0


def test_closed_account_remains_in_user_balance_history(db):
    user = create_user(db)
    wallet = create_wallet(db, user)

    account = create_account(
        db,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        scope=LedgerAccountScope.USER,
        normal_balance=LedgerNormalBalance.CREDIT,
        user_id=user.id,
        wallet_id=wallet.id,
        status=LedgerAccountStatus.CLOSED,
    )

    results = get_user_ledger_account_balances(db, user.id)

    assert len(results) == 1
    assert results[0].account_id == account.id


def test_missing_ledger_account_raises_not_found(db):
    with pytest.raises(LedgerAccountNotFoundError):
        get_ledger_account_balance(db, 999999999)