import csv
import io
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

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
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.split_execution import (
    SplitAllocation,
    SplitAllocationStatus,
    SplitExecution,
    SplitExecutionStatus,
    SplitExecutionType,
)
from tests.conftest import TestingSessionLocal
from tests.test_wallets import create_verified_user


def _create_wallet_and_ledger(client, caplog, email):
    headers = create_verified_user(client, caplog, email)
    response = client.post(
        "/api/v1/wallets",
        headers=headers,
        json={"name": "History Wallet", "category": "savings"},
    )
    assert response.status_code == 201

    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == email).one()
    wallet = db.get(Wallet, response.json()["id"])
    unique = uuid4().hex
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

    platform_account = LedgerAccount(
        account_code=f"SETTLE-{unique[:20]}",
        name="Settlement Control",
        scope=LedgerAccountScope.PLATFORM,
        account_type=LedgerAccountType.SETTLEMENT_CASH,
        normal_balance=LedgerNormalBalance.DEBIT,
        currency_code="NGN",
        user_id=None,
    )
    db.add(platform_account)
    db.commit()
    db.refresh(user)
    db.refresh(wallet)
    db.refresh(account)
    db.refresh(platform_account)
    return db, headers, user, wallet, account, platform_account


def _create_transaction(
    db,
    user,
    wallet_account,
    platform_account,
    *,
    status=JournalTransactionStatus.POSTED,
    transaction_type=JournalTransactionType.WALLET_ALLOCATION,
    description="Wallet allocation",
    reference=None,
    amount_minor=12500,
):
    unique = uuid4().hex
    transaction = JournalTransaction(
        transaction_reference=reference or f"TX-{unique}",
        transaction_type=transaction_type,
        status=status,
        currency_code="NGN",
        description=description,
        idempotency_scope=f"history-{unique}",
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
    db.add_all([
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=wallet_account.id,
            line_number=1,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=amount_minor,
            currency_code="NGN",
        ),
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=platform_account.id,
            line_number=2,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount_minor,
            currency_code="NGN",
        ),
    ])
    db.commit()
    db.refresh(transaction)
    return transaction


def test_transaction_history_filters_status_type_search_and_pagination(
    client, caplog
):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "transaction-history@example.com"
        )
    )
    try:
        posted = _create_transaction(
            db, user, wallet_account, platform_account,
            status=JournalTransactionStatus.POSTED,
            description="Monthly savings allocation",
            reference="PS-HISTORY-POSTED",
        )
        _create_transaction(
            db, user, wallet_account, platform_account,
            status=JournalTransactionStatus.POSTED,
            description="Monthly savings second allocation",
            reference="PS-HISTORY-POSTED-SECOND",
        )
        _create_transaction(
            db, user, wallet_account, platform_account,
            status=JournalTransactionStatus.PENDING,
            description="Pending savings allocation",
            reference="PS-HISTORY-PENDING",
        )
        _create_transaction(
            db, user, wallet_account, platform_account,
            status=JournalTransactionStatus.FAILED,
            description="Failed savings allocation",
            reference="PS-HISTORY-FAILED",
        )

        response = client.get(
            "/api/v1/transactions",
            headers=headers,
            params={
                "status": "posted",
                "transaction_type": "wallet_allocation",
                "search": "Monthly",
                "limit": 1,
                "offset": 1,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["id"] == posted.id
        assert data[0]["amount_minor"] == 12500
        assert data[0]["status"] == "posted"
    finally:
        db.close()


def test_transaction_detail_exposes_only_user_ledger_entries(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "transaction-detail@example.com"
        )
    )
    try:
        transaction = _create_transaction(
            db, user, wallet_account, platform_account
        )
        response = client.get(
            f"/api/v1/transactions/{transaction.id}",
            headers=headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == transaction.id
        assert len(data["entries"]) == 1
        assert data["entries"][0]["account_type"] == "customer_wallet"
        assert data["entries"][0]["amount_minor"] == 12500
    finally:
        db.close()


def test_user_cannot_retrieve_another_users_transaction(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "transaction-owner@example.com"
        )
    )
    try:
        other = User(
            email=f"{uuid4().hex}@example.com",
            password_hash="test-password-hash",
            first_name="Other",
            last_name="User",
            country_code="NG",
            is_email_verified=True,
        )
        db.add(other)
        db.flush()
        transaction = JournalTransaction(
            transaction_reference=f"OTHER-{uuid4().hex}",
            transaction_type=JournalTransactionType.SALARY_RECEIPT,
            status=JournalTransactionStatus.POSTED,
            currency_code="NGN",
            idempotency_scope=f"other-{uuid4().hex}",
            idempotency_key=uuid4().hex,
            user_id=other.id,
            posted_at=datetime.now(timezone.utc),
        )
        db.add(transaction)
        db.commit()

        response = client.get(
            f"/api/v1/transactions/{transaction.id}",
            headers=headers,
        )
        assert response.status_code == 404
    finally:
        db.close()


def test_wallet_transaction_history_is_scoped_to_owned_wallet(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "wallet-transaction-history@example.com"
        )
    )
    try:
        transaction = _create_transaction(
            db, user, wallet_account, platform_account,
            description="Wallet-only history item",
        )
        response = client.get(
            f"/api/v1/wallets/{wallet.id}/transactions",
            headers=headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["id"] == transaction.id
        assert data[0]["amount_minor"] == 12500
    finally:
        db.close()


def test_user_cannot_view_another_users_wallet_transaction_history(
    client, caplog
):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "wallet-history-owner@example.com"
        )
    )
    try:
        other_user = User(
            email=f"{uuid4().hex}@example.com",
            password_hash="test-password-hash",
            first_name="Other",
            last_name="Owner",
            country_code="NG",
            is_email_verified=True,
        )
        db.add(other_user)
        db.flush()
        other_wallet = Wallet(
            user_id=other_user.id,
            name="Private Wallet",
            category=WalletCategory.SAVINGS,
            currency_code="NGN",
        )
        db.add(other_wallet)
        db.flush()

        db.commit()
        response = client.get(
            f"/api/v1/wallets/{other_wallet.id}/transactions",
            headers=headers,
        )
        assert response.status_code == 404
    finally:
        db.close()



def test_transaction_receipt_returns_user_scoped_receipt_data(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "transaction-receipt@example.com"
        )
    )
    try:
        transaction = _create_transaction(
            db,
            user,
            wallet_account,
            platform_account,
            description="Monthly Wallet allocation",
            reference="PS-RECEIPT-001",
            amount_minor=45000,
        )
        response = client.get(
            f"/api/v1/transactions/{transaction.id}/receipt",
            headers=headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert data["transaction_reference"] == "PS-RECEIPT-001"
        assert data["amount_minor"] == 45000
        assert data["receipt_issued_at"] is not None
        assert data["split_execution"] is None
        assert len(data["entries"]) == 1
        assert data["entries"][0]["account_type"] == "customer_wallet"
    finally:
        db.close()


def test_user_cannot_view_another_users_transaction_receipt(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "transaction-receipt-owner@example.com"
        )
    )
    try:
        other_user = User(
            email=f"{uuid4().hex}@example.com",
            password_hash="test-password-hash",
            first_name="Receipt",
            last_name="Owner",
            country_code="NG",
            is_email_verified=True,
        )
        db.add(other_user)
        db.flush()
        transaction = JournalTransaction(
            transaction_reference=f"RECEIPT-PRIVATE-{uuid4().hex}",
            transaction_type=JournalTransactionType.SALARY_RECEIPT,
            status=JournalTransactionStatus.POSTED,
            currency_code="NGN",
            idempotency_scope=f"receipt-private-{uuid4().hex}",
            idempotency_key=uuid4().hex,
            user_id=other_user.id,
            posted_at=datetime.now(timezone.utc),
        )
        db.add(transaction)
        db.commit()

        response = client.get(
            f"/api/v1/transactions/{transaction.id}/receipt",
            headers=headers,
        )
        assert response.status_code == 404
    finally:
        db.close()


def test_transaction_csv_export_respects_filters_and_sanitizes_text(
    client, caplog
):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "transaction-csv-export@example.com"
        )
    )
    try:
        transaction = _create_transaction(
            db,
            user,
            wallet_account,
            platform_account,
            description="=HYPERLINK(\"https://malicious.example\")",
            reference="PS-CSV-SAFE-001",
            amount_minor=87500,
        )
        _create_transaction(
            db,
            user,
            wallet_account,
            platform_account,
            description="Different transaction",
            reference="PS-CSV-OTHER-002",
            amount_minor=10000,
        )

        response = client.get(
            "/api/v1/transactions/export.csv",
            headers=headers,
            params={
                "status": "posted",
                "transaction_type": "wallet_allocation",
                "search": "PS-CSV-SAFE-001",
            },
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment;" in response.headers["content-disposition"]
        assert "PS-CSV-SAFE-001" in response.text
        assert "PS-CSV-OTHER-002" not in response.text
        assert "'=HYPERLINK(" in response.text
        assert "user_debit_minor" in response.text
        assert "user_credit_minor" in response.text
        assert "87500" in response.text
        rows = list(csv.DictReader(io.StringIO(response.text)))
        assert len(rows) == 1
        assert rows[0]["user_debit_minor"] == "87500"
        assert rows[0]["user_credit_minor"] == "0"
    finally:
        db.close()


def test_transaction_csv_export_is_user_scoped(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "transaction-csv-owner@example.com"
        )
    )
    try:
        _create_transaction(
            db,
            user,
            wallet_account,
            platform_account,
            reference="PS-CSV-OWNER-ONLY",
        )
        other_user = User(
            email=f"{uuid4().hex}@example.com",
            password_hash="test-password-hash",
            first_name="CSV",
            last_name="Other",
            country_code="NG",
            is_email_verified=True,
        )
        db.add(other_user)
        db.flush()
        other_transaction = JournalTransaction(
            transaction_reference="PS-CSV-PRIVATE-OTHER",
            transaction_type=JournalTransactionType.SALARY_RECEIPT,
            status=JournalTransactionStatus.POSTED,
            currency_code="NGN",
            idempotency_scope=f"csv-private-{uuid4().hex}",
            idempotency_key=uuid4().hex,
            user_id=other_user.id,
            posted_at=datetime.now(timezone.utc),
        )
        db.add(other_transaction)
        db.commit()

        response = client.get(
            "/api/v1/transactions/export.csv",
            headers=headers,
        )
        assert response.status_code == 200
        assert "PS-CSV-OWNER-ONLY" in response.text
        assert "PS-CSV-PRIVATE-OTHER" not in response.text
    finally:
        db.close()



def test_salary_receipt_contains_split_execution_snapshots(client, caplog):
    headers = create_verified_user(
        client, caplog, "salary-receipt-split-snapshot@example.com"
    )
    db = TestingSessionLocal()
    user = db.query(User).filter(
        User.email == "salary-receipt-split-snapshot@example.com"
    ).one()
    try:
        salary_account = SalaryAccount(
            user_id=user.id,
            status=SalaryAccountStatus.PENDING,
            currency_code="NGN",
        )
        db.add(salary_account)
        db.flush()

        receipt = JournalTransaction(
            transaction_reference="PS-SALARY-RECEIPT-SNAPSHOT",
            transaction_type=JournalTransactionType.SALARY_RECEIPT,
            status=JournalTransactionStatus.POSTED,
            currency_code="NGN",
            description="Monthly salary",
            idempotency_scope="salary-receipt-snapshot",
            idempotency_key="salary-receipt-snapshot",
            user_id=user.id,
            posted_at=datetime.now(timezone.utc),
        )
        db.add(receipt)
        db.flush()

        execution = SplitExecution(
            user_id=user.id,
            salary_account_id=salary_account.id,
            salary_receipt_transaction_id=receipt.id,
            execution_type=SplitExecutionType.AUTOMATIC,
            status=SplitExecutionStatus.PARTIALLY_COMPLETED,
            idempotency_key="salary-receipt-split-snapshot",
            currency_code="NGN",
            original_salary_minor=100000,
            available_minor=100000,
            allocated_minor=25000,
            remaining_minor=75000,
        )
        db.add(execution)
        db.flush()

        allocation = SplitAllocation(
            split_execution_id=execution.id,
            rule_name_snapshot="Emergency savings",
            allocation_type_snapshot="fixed",
            allocation_value_snapshot=Decimal("25000"),
            priority_snapshot=1,
            destination_type="wallet",
            destination_id_snapshot=88,
            destination_name_snapshot="Emergency Wallet",
            destination_category_snapshot="savings",
            requested_minor=25000,
            available_minor=100000,
            allocated_minor=25000,
            status=SplitAllocationStatus.ALLOCATED,
        )
        db.add(allocation)
        db.commit()

        response = client.get(
            f"/api/v1/transactions/{receipt.id}/receipt",
            headers=headers,
        )
        assert response.status_code == 200
        data = response.json()
        split = data["split_execution"]
        assert split["status"] == "partially_completed"
        assert split["original_salary_minor"] == 100000
        assert split["allocated_minor"] == 25000
        assert split["remaining_minor"] == 75000
        assert split["allocations"][0]["rule_name"] == "Emergency savings"
        assert split["allocations"][0]["destination_name"] == "Emergency Wallet"
        assert split["allocations"][0]["status"] == "allocated"
    finally:
        db.close()
