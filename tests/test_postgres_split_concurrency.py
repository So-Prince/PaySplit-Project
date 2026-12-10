"""PostgreSQL-only concurrency regression tests.

The normal suite uses SQLite. These tests use an isolated PostgreSQL URL
provided by CI and deliberately synchronize both transactions after their
initial idempotency lookup, before either can acquire the salary-account lock.
"""
from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.core.security import hash_password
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
    LedgerAccountType,
)
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.split_execution import (
    SplitExecution,
    SplitExecutionType,
)
from app.models.user import User
from app.services import split_execution as split_service
from app.services.ledger_posting import post_journal_transaction


POSTGRES_URL = os.getenv("PAY_SPLIT_POSTGRES_TEST_URL")
pytestmark = pytest.mark.skipif(
    not POSTGRES_URL,
    reason="PAY_SPLIT_POSTGRES_TEST_URL is required for PostgreSQL concurrency tests",
)


def test_concurrent_manual_split_attempts_create_one_execution(monkeypatch):
    """Same receipt + type + key must resolve to one committed execution."""
    engine = create_engine(
        POSTGRES_URL,
        pool_size=5,
        max_overflow=0,
        pool_pre_ping=True,
    )
    Session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    suffix = uuid.uuid4().hex
    now = datetime.now(timezone.utc)

    monkeypatch.setattr(
        split_service,
        "enforce_eligibility",
        lambda db, user, operation: None,
    )
    monkeypatch.setattr(
        split_service,
        "create_notification",
        lambda *args, **kwargs: None,
    )

    setup = Session()
    try:
        user = User(
            first_name="Concurrency",
            last_name="Test",
            country_code="NG",
            phone_number=f"+23480{suffix[:8]}",
            profile_completed_at=now,
            email=f"split-concurrency-{suffix}@example.com",
            password_hash=hash_password("StrongPassword123!"),
            is_email_verified=True,
            is_active=True,
        )
        setup.add(user)
        setup.flush()

        salary_account = SalaryAccount(
            user_id=user.id,
            provider_name="hepaid",
            provider_account_reference=f"concurrency-{suffix}",
            bank_name="Test Bank",
            account_name="Concurrency Test",
            account_number_encrypted="test-encrypted-account-number",
            account_number_last4="1234",
            currency_code="NGN",
            status=SalaryAccountStatus.ACTIVE,
            provisioned_at=now,
        )
        setup.add(salary_account)
        setup.flush()

        salary_ledger = LedgerAccount(
            account_code=f"salary-concurrency-{suffix}",
            name="Customer Salary",
            scope=LedgerAccountScope.USER,
            account_type=LedgerAccountType.CUSTOMER_SALARY,
            normal_balance=LedgerNormalBalance.CREDIT,
            currency_code="NGN",
            user_id=user.id,
            salary_account_id=salary_account.id,
        )
        setup.add(salary_ledger)
        setup.flush()

        clearing_ledger = LedgerAccount(
            account_code=f"concurrency-clearing-{suffix}",
            name="Test salary clearing",
            scope=LedgerAccountScope.PLATFORM,
            account_type=LedgerAccountType.SUSPENSE,
            normal_balance=LedgerNormalBalance.CREDIT,
            currency_code="NGN",
        )
        setup.add(clearing_ledger)
        setup.flush()

        receipt = JournalTransaction(
            transaction_reference=f"salary-concurrency-{suffix}",
            transaction_type=JournalTransactionType.SALARY_RECEIPT,
            status=JournalTransactionStatus.PENDING,
            currency_code="NGN",
            description="PostgreSQL concurrency test receipt",
            idempotency_scope=f"concurrency-test:{suffix}",
            idempotency_key=suffix,
            user_id=user.id,
        )
        setup.add(receipt)
        setup.flush()
        setup.add_all([
            LedgerEntry(
                journal_transaction_id=receipt.id,
                ledger_account_id=clearing_ledger.id,
                line_number=1,
                direction=LedgerEntryDirection.DEBIT,
                amount_minor=250_000,
                currency_code="NGN",
            ),
            LedgerEntry(
                journal_transaction_id=receipt.id,
                ledger_account_id=salary_ledger.id,
                line_number=2,
                direction=LedgerEntryDirection.CREDIT,
                amount_minor=250_000,
                currency_code="NGN",
            ),
        ])
        setup.flush()
        post_journal_transaction(setup, receipt.id)
        setup.commit()

        user_id = user.id
        receipt_id = receipt.id
    except Exception:
        setup.rollback()
        raise
    finally:
        setup.close()

    # Force both requests to complete their initial "no execution exists"
    # lookup before either request proceeds to SELECT ... FOR UPDATE.
    initial_lookup_barrier = threading.Barrier(2)
    thread_state = threading.local()

    def synchronize_initial_lookup(
        conn, cursor, statement, parameters, context, executemany
    ):
        normalized = " ".join(statement.lower().split())
        if (
            getattr(thread_state, "synchronize", False)
            and "from split_executions" in normalized
            and "salary_receipt_transaction_id" in normalized
        ):
            thread_state.synchronize = False
            initial_lookup_barrier.wait(timeout=10)

    event.listen(engine, "before_cursor_execute", synchronize_initial_lookup)

    def execute_once():
        db = Session()
        thread_state.synchronize = True
        try:
            result = split_service.execute_split_for_salary_receipt(
                db,
                receipt_id=receipt_id,
                user_id=user_id,
                execution_type=SplitExecutionType.MANUAL,
                idempotency_key=f"manual-concurrency-{suffix}",
            )
            result_id = result.id
            db.commit()
            return result_id
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(execute_once)
            second = pool.submit(execute_once)
            first_id = first.result(timeout=30)
            second_id = second.result(timeout=30)
    finally:
        event.remove(engine, "before_cursor_execute", synchronize_initial_lookup)

    verify = Session()
    try:
        executions = verify.scalars(
            select(SplitExecution).where(
                SplitExecution.salary_receipt_transaction_id == receipt_id,
                SplitExecution.execution_type == SplitExecutionType.MANUAL,
            )
        ).all()

        assert first_id == second_id
        assert len(executions) == 1
        assert executions[0].id == first_id
        assert executions[0].idempotency_key == (
            f"manual-concurrency-{suffix}"
        )
        assert executions[0].available_minor == 250_000
        assert executions[0].allocated_minor == 0
        assert executions[0].remaining_minor == 250_000
    finally:
        verify.close()
        engine.dispose()
