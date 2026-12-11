from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
)
from app.models.salary_account import SalaryAccount, SalaryAccountStatus
from app.models.split_execution import (
    SplitExecution,
    SplitExecutionStatus,
    SplitExecutionType,
)
from app.models.user import User
from tests.conftest import TestingSessionLocal
from tests.test_wallets import create_verified_user


def _create_execution_history(client, caplog, email):
    headers = create_verified_user(client, caplog, email)
    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == email).one()

    salary_account = SalaryAccount(
        user_id=user.id,
        status=SalaryAccountStatus.PENDING,
    )
    db.add(salary_account)
    db.flush()

    now = datetime.now(timezone.utc)
    created = []

    for index, execution_status in enumerate(
        [
            SplitExecutionStatus.SUCCESSFUL,
            SplitExecutionStatus.PARTIALLY_COMPLETED,
            SplitExecutionStatus.FAILED,
        ],
        start=1,
    ):
        receipt = JournalTransaction(
            transaction_reference=f"HISTORY-RECEIPT-{uuid4().hex}",
            transaction_type=JournalTransactionType.SALARY_RECEIPT,
            status=JournalTransactionStatus.POSTED,
            currency_code="NGN",
            idempotency_scope=f"history-receipt-{uuid4().hex}",
            idempotency_key=uuid4().hex,
            user_id=user.id,
            posted_at=now,
        )
        db.add(receipt)
        db.flush()

        allocated = 10000 if execution_status != SplitExecutionStatus.FAILED else 0
        remaining = 90000 if allocated else 100000
        execution = SplitExecution(
            user_id=user.id,
            salary_account_id=salary_account.id,
            salary_receipt_transaction_id=receipt.id,
            execution_type=SplitExecutionType.AUTOMATIC,
            status=execution_status,
            idempotency_key=f"history-execution-key-{index}-{uuid4().hex}",
            currency_code="NGN",
            original_salary_minor=100000,
            available_minor=100000,
            allocated_minor=allocated,
            remaining_minor=remaining,
            initiated_at=now,
            completed_at=now,
            created_at=now - timedelta(days=3 - index),
        )
        db.add(execution)
        db.flush()
        created.append(execution.id)

    db.commit()
    db.close()
    return headers, created


def test_split_execution_history_filters_by_status_and_date(
    client, caplog
):
    headers, execution_ids = _create_execution_history(
        client,
        caplog,
        "split-history-filter@example.com",
    )

    response = client.get(
        "/api/v1/split-executions",
        headers=headers,
        params={"status": "partially_completed"},
    )

    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["id"] == execution_ids[1]
    assert data[0]["status"] == "partially_completed"

    date_response = client.get(
        "/api/v1/split-executions",
        headers=headers,
        params={
            "from_date": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
        },
    )

    assert date_response.status_code == 200
    assert {item["id"] for item in date_response.json()} == {
        execution_ids[1],
        execution_ids[2],
    }


def test_split_execution_history_rejects_invalid_date_range(client, caplog):
    headers, _ = _create_execution_history(
        client,
        caplog,
        "split-history-invalid-date@example.com",
    )

    response = client.get(
        "/api/v1/split-executions",
        headers=headers,
        params={
            "from_date": "2026-12-10T00:00:00+00:00",
            "to_date": "2026-12-01T00:00:00+00:00",
        },
    )

    assert response.status_code == 422
