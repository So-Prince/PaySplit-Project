import pytest
from sqlalchemy import select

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
from app.models.provider_funding import ProviderFundingTransfer
from app.services.ledger_posting import post_journal_transaction
from app.services.provider_funding import (
    ProviderFundingError,
    _provider_clearing_account,
    record_verified_provider_funding,
)
from tests.conftest import TestingSessionLocal


def _seed_source_balance(db, amount_minor=125_000):
    source = _provider_clearing_account(
        db, provider="simulation", currency_code="NGN"
    )
    suspense = LedgerAccount(
        account_code="test-suspense:ngn",
        name="Test suspense",
        scope=LedgerAccountScope.PLATFORM,
        account_type=LedgerAccountType.SUSPENSE,
        normal_balance=LedgerNormalBalance.CREDIT,
        currency_code="NGN",
        status=LedgerAccountStatus.ACTIVE,
    )
    db.add(suspense)
    db.flush()
    journal = JournalTransaction(
        transaction_reference="test_seed_provider_liquidity",
        transaction_type=JournalTransactionType.ADJUSTMENT,
        status=JournalTransactionStatus.PENDING,
        currency_code="NGN",
        description="Test-only opening source provider liquidity",
        idempotency_scope="test_provider_funding",
        idempotency_key="seed:simulation:001",
        user_id=None,
    )
    db.add(journal)
    db.flush()
    db.add_all([
        LedgerEntry(
            journal_transaction_id=journal.id,
            ledger_account_id=source.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=amount_minor,
            currency_code="NGN",
        ),
        LedgerEntry(
            journal_transaction_id=journal.id,
            ledger_account_id=suspense.id,
            line_number=2,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount_minor,
            currency_code="NGN",
        ),
    ])
    db.flush()
    post_journal_transaction(db, journal.id)


def _record(db, **overrides):
    values = {
        "source_provider": "simulation",
        "destination_provider": "paystack",
        "source_provider_reference": "settlement_batch_001",
        "destination_provider_reference": "paystack_funding_001",
        "amount_minor": 125_000,
        "currency_code": "NGN",
        "idempotency_key": "funding:simulation:batch:001",
    }
    values.update(overrides)
    return record_verified_provider_funding(db, **values)


def test_confirmed_funding_posts_pooled_asset_movement_once(client):
    db = TestingSessionLocal()
    try:
        _seed_source_balance(db)\n        transfer = _record(db)
        db.commit()

        assert transfer.id is not None
        assert transfer.journal_transaction_id is not None
        journal = db.get(JournalTransaction, transfer.journal_transaction_id)
        assert journal.status == JournalTransactionStatus.POSTED
        assert journal.transaction_type.value == "adjustment"

        entries = db.scalars(
            select(LedgerEntry).where(
                LedgerEntry.journal_transaction_id == journal.id
            ).order_by(LedgerEntry.line_number)
        ).all()
        assert len(entries) == 2
        assert entries[0].direction == LedgerEntryDirection.DEBIT
        assert entries[1].direction == LedgerEntryDirection.CREDIT
        assert all(entry.amount_minor == 125_000 for entry in entries)

        accounts = {
            account.id: account
            for account in db.scalars(
                select(LedgerAccount).where(
                    LedgerAccount.id.in_([e.ledger_account_id for e in entries])
                )
            ).all()
        }
        assert accounts[entries[0].ledger_account_id].account_code == "paystack-clearing:ngn"
        assert accounts[entries[1].ledger_account_id].account_type.value == "provider_clearing"

        repeated = _record(db)
        db.commit()
        assert repeated.id == transfer.id
        assert db.query(ProviderFundingTransfer).count() == 1
        assert db.query(JournalTransaction).filter(
            JournalTransaction.idempotency_scope == "provider_funding_transfer"
        ).count() == 1
    finally:
        db.close()


def test_funding_idempotency_key_cannot_be_reused_with_different_amount(client):
    db = TestingSessionLocal()
    try:
        _seed_source_balance(db)\n        _record(db)
        db.commit()
        with pytest.raises(ProviderFundingError, match="conflicting"):
            _record(db, amount_minor=999_999)
        db.rollback()
    finally:
        db.close()


def test_funding_requires_distinct_providers_and_positive_minor_units(client):
    db = TestingSessionLocal()
    try:
        with pytest.raises(ProviderFundingError, match="distinct"):
            _record(db, destination_provider="simulation")
        with pytest.raises(ProviderFundingError, match="positive integer"):
            _record(db, amount_minor=0)
        with pytest.raises(ProviderFundingError, match="source provider reference"):
            _record(db, source_provider_reference=" ")
    finally:
        db.close()

def test_funding_cannot_exceed_confirmed_source_provider_balance(client):
    db = TestingSessionLocal()
    try:
        with pytest.raises(ProviderFundingError, match="exceeds the source"):
            _record(db)
        db.rollback()
        assert db.query(ProviderFundingTransfer).count() == 0
    finally:
        db.close()
