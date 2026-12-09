from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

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
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.user import User
from app.services.statements import get_statement_data, render_statement_pdf
from tests.conftest import TestingSessionLocal
from tests.test_transactions import _create_wallet_and_ledger
from tests.test_wallets import create_verified_user


def _add_wallet_ledger_event(
    db,
    user,
    wallet_account,
    platform_account,
    *,
    posted_at,
    direction,
    amount_minor,
):
    unique = uuid4().hex
    transaction = JournalTransaction(
        transaction_reference=f"STMT-{unique}",
        transaction_type=JournalTransactionType.WALLET_ALLOCATION,
        status=JournalTransactionStatus.POSTED,
        currency_code="NGN",
        description="Statement test movement",
        idempotency_scope=f"statement-{unique}",
        idempotency_key=unique,
        user_id=user.id,
        created_at=posted_at,
        posted_at=posted_at,
    )
    counter_direction = (
        LedgerEntryDirection.CREDIT
        if direction == LedgerEntryDirection.DEBIT
        else LedgerEntryDirection.DEBIT
    )
    db.add(transaction)
    db.flush()
    db.add_all([
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=wallet_account.id,
            line_number=1,
            direction=direction,
            amount_minor=amount_minor,
            currency_code="NGN",
        ),
        LedgerEntry(
            journal_transaction_id=transaction.id,
            ledger_account_id=platform_account.id,
            line_number=2,
            direction=counter_direction,
            amount_minor=amount_minor,
            currency_code="NGN",
        ),
    ])
    db.commit()
    return transaction


def test_statement_data_calculates_opening_running_and_closing_balances(
    client, caplog
):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "statement-balances@example.com"
        )
    )
    try:
        today = datetime.now(timezone.utc).date()
        before_period = datetime.combine(
            today - timedelta(days=1),
            datetime.min.time(),
            tzinfo=timezone.utc,
        )
        first_movement = datetime.combine(
            today,
            datetime.min.time(),
            tzinfo=timezone.utc,
        ) + timedelta(hours=9)
        second_movement = first_movement + timedelta(hours=1)

        _add_wallet_ledger_event(
            db, user, wallet_account, platform_account,
            posted_at=before_period,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=50000,
        )
        _add_wallet_ledger_event(
            db, user, wallet_account, platform_account,
            posted_at=first_movement,
            direction=LedgerEntryDirection.DEBIT,
            amount_minor=10000,
        )
        _add_wallet_ledger_event(
            db, user, wallet_account, platform_account,
            posted_at=second_movement,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=2500,
        )

        statement = get_statement_data(
            db,
            wallet_account,
            start_date=today,
            end_date=today,
        )
        assert statement["opening_balance_minor"] == 50000
        assert statement["total_debits_minor"] == 10000
        assert statement["total_credits_minor"] == 2500
        assert statement["closing_balance_minor"] == 42500
        assert [row["balance_minor"] for row in statement["rows"]] == [
            40000,
            42500,
        ]

        pdf = render_statement_pdf(statement)
        assert pdf.startswith(b"%PDF-")
    finally:
        db.close()


def test_wallet_statement_endpoint_returns_pdf_and_validates_dates(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "wallet-statement-api@example.com"
        )
    )
    try:
        today = datetime.now(timezone.utc).date()
        response = client.get(
            f"/api/v1/wallets/{wallet.id}/statement.pdf",
            headers=headers,
            params={
                "start_date": today.isoformat(),
                "end_date": today.isoformat(),
            },
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/pdf")
        assert "attachment;" in response.headers["content-disposition"]
        assert response.headers["cache-control"] == "private, no-store"
        assert response.content.startswith(b"%PDF-")

        invalid = client.get(
            f"/api/v1/wallets/{wallet.id}/statement.pdf",
            headers=headers,
            params={
                "start_date": today.isoformat(),
                "end_date": (today - timedelta(days=1)).isoformat(),
            },
        )
        assert invalid.status_code == 422
    finally:
        db.close()


def test_user_cannot_download_another_users_wallet_statement(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "wallet-statement-owner@example.com"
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
        from app.models.destinations import Wallet, WalletCategory
        other_wallet = Wallet(
            user_id=other.id,
            name="Private Wallet",
            category=WalletCategory.SAVINGS,
            currency_code="NGN",
        )
        db.add(other_wallet)
        db.commit()

        today = date.today()
        response = client.get(
            f"/api/v1/wallets/{other_wallet.id}/statement.pdf",
            headers=headers,
            params={
                "start_date": today.isoformat(),
                "end_date": today.isoformat(),
            },
        )
        assert response.status_code == 404
    finally:
        db.close()


def test_salary_account_statement_endpoint_returns_pdf(client, caplog):
    headers = create_verified_user(
        client, caplog, "salary-statement-api@example.com"
    )
    db = TestingSessionLocal()
    try:
        user = db.query(User).filter(
            User.email == "salary-statement-api@example.com"
        ).one()
        salary_account = SalaryAccount(
            user_id=user.id,
            status=SalaryAccountStatus.PENDING,
            currency_code="NGN",
        )
        db.add(salary_account)
        db.flush()
        salary_ledger = LedgerAccount(
            account_code=f"salary-statement-{uuid4().hex[:16]}",
            name="Customer Salary Account",
            scope=LedgerAccountScope.USER,
            account_type=LedgerAccountType.CUSTOMER_SALARY,
            normal_balance=LedgerNormalBalance.CREDIT,
            currency_code="NGN",
            user_id=user.id,
            salary_account_id=salary_account.id,
        )
        db.add(salary_ledger)
        db.commit()

        today = date.today()
        response = client.get(
            "/api/v1/salary-account/statement.pdf",
            headers=headers,
            params={
                "start_date": today.isoformat(),
                "end_date": today.isoformat(),
            },
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/pdf")
        assert response.headers["cache-control"] == "private, no-store"
        assert response.content.startswith(b"%PDF-")

        historical = client.get(
            "/api/v1/salary-account/statement.pdf",
            headers=headers,
            params={
                "salary_account_id": salary_account.id,
                "start_date": today.isoformat(),
                "end_date": today.isoformat(),
            },
        )
        assert historical.status_code == 200
        assert historical.content.startswith(b"%PDF-")
    finally:
        db.close()


def test_statement_period_is_limited_to_one_year(client, caplog):
    db, headers, user, wallet, wallet_account, platform_account = (
        _create_wallet_and_ledger(
            client, caplog, "statement-period-limit@example.com"
        )
    )
    try:
        today = date.today()
        response = client.get(
            f"/api/v1/wallets/{wallet.id}/statement.pdf",
            headers=headers,
            params={
                "start_date": (today - timedelta(days=366)).isoformat(),
                "end_date": today.isoformat(),
            },
        )
        assert response.status_code == 422
    finally:
        db.close()
