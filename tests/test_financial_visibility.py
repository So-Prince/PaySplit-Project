from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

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
    LedgerAccountType,
    LedgerNormalBalance,
)
from app.models.user import User
from app.api.v1.endpoints.transactions import _transaction_amount
from app.services.financial_visibility import (
    ensure_wallet_can_be_archived,
    get_wallet_financial_summary,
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


def create_wallet_context(db):
    unique = uuid4().hex
    user = User(
        email=f"{unique}@example.com",
        password_hash="test-password-hash",
        first_name="Financial",
        last_name="Visibility",
        country_code="NG",
    )
    db.add(user)
    db.flush()

    wallet = Wallet(
        user_id=user.id,
        name="Phase 9 Wallet",
        category=WalletCategory.SAVINGS,
        target_amount=1000,
        currency_code="NGN",
    )
    db.add(wallet)
    db.flush()

    account = LedgerAccount(
        account_code=f"WALLET-{unique[:20]}",
        name=wallet.name,
        scope=LedgerAccountScope.USER,
        account_type=LedgerAccountType.CUSTOMER_WALLET,
        normal_balance=LedgerNormalBalance.CREDIT,
        currency_code="NGN",
        user_id=user.id,
        wallet_id=wallet.id,
    )
    db.add(account)
    db.flush()
    return user, wallet, account


def add_transaction(db, user, account, status, amount_minor):
    unique = uuid4().hex
    transaction = JournalTransaction(
        transaction_reference=f"VIS-{unique}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=status,
        currency_code="NGN",
        idempotency_scope=f"visibility-{unique}",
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

    db.add(
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=1,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount_minor,
            currency_code="NGN",
        )
    )
    db.flush()
    return transaction


def test_wallet_summary_uses_posted_entries_only(db):
    user, wallet, account = create_wallet_context(db)
    add_transaction(db, user, account, JournalTransactionStatus.POSTED, 12500)
    add_transaction(db, user, account, JournalTransactionStatus.PENDING, 50000)
    add_transaction(db, user, account, JournalTransactionStatus.FAILED, 75000)

    summary = get_wallet_financial_summary(db, wallet)

    assert str(summary["balance"]) == "125.00"
    assert summary["balance_status"] == "available"
    assert str(summary["target_progress"]) == "12.50"


def test_wallet_with_no_ledger_account_has_explicit_zero_balance(db):
    unique = uuid4().hex
    user = User(
        email=f"{unique}@example.com",
        password_hash="test-password-hash",
        first_name="No",
        last_name="Ledger",
        country_code="NG",
    )
    db.add(user)
    db.flush()
    wallet = Wallet(
        user_id=user.id,
        name="Uninitialized",
        category=WalletCategory.SAVINGS,
        target_amount=100,
        currency_code="NGN",
    )
    db.add(wallet)
    db.flush()

    summary = get_wallet_financial_summary(db, wallet)

    assert str(summary["balance"]) == "0.00"
    assert summary["balance_status"] == "not_initialized"
    assert str(summary["target_progress"]) == "0.00"


def test_wallet_with_funds_cannot_be_archived(db):
    user, wallet, account = create_wallet_context(db)
    add_transaction(db, user, account, JournalTransactionStatus.POSTED, 100)

    with pytest.raises(HTTPException) as error:
        ensure_wallet_can_be_archived(db, wallet)

    assert error.value.status_code == 409



def test_transaction_amount_sums_all_debit_entries(db):
    user, wallet, account = create_wallet_context(db)
    unique = uuid4().hex
    transaction = JournalTransaction(
        transaction_reference=f"AMOUNT-{unique}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=JournalTransactionStatus.POSTED,
        currency_code="NGN",
        idempotency_scope=f"amount-{unique}",
        idempotency_key=unique,
        user_id=user.id,
        posted_at=datetime.now(timezone.utc),
    )
    db.add(transaction)
    db.flush()

    db.add_all([
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=10000,
            currency_code="NGN",
        ),
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=2,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=2500,
            currency_code="NGN",
        ),
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=3,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=12500,
            currency_code="NGN",
        ),
    ])
    db.flush()

    assert _transaction_amount(db, transaction.id) == 12500



def test_wallet_target_progress_never_goes_below_zero(db):
    user, wallet, account = create_wallet_context(db)
    add_transaction(
        db,
        user,
        account,
        JournalTransactionStatus.POSTED,
        100,
    )
    # A debit against a credit-normal Wallet produces a negative ledger
    # balance. Progress is a UI metric and must remain within 0..100.
    transaction = JournalTransaction(
        transaction_reference=f"NEG-{uuid4().hex}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=JournalTransactionStatus.POSTED,
        currency_code="NGN",
        idempotency_scope=f"negative-{uuid4().hex}",
        idempotency_key=uuid4().hex,
        user_id=user.id,
        posted_at=datetime.now(timezone.utc),
    )
    db.add(transaction)
    db.flush()
    db.add(
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=account.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=500,
            currency_code="NGN",
        )
    )
    db.flush()

    summary = get_wallet_financial_summary(db, wallet)

    assert summary["balance"] == -4
    assert summary["target_progress"] == 0
