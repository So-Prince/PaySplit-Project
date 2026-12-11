import pytest
from sqlalchemy.exc import IntegrityError

from datetime import date, datetime, timezone
from app.models.salary_provisioning import SalaryProvisioningStatus
from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProviderResult,
)
from app.services import salary_provisioning
from app.core.encryption import (
    decrypt_salary_account_number,
    encrypt_salary_account_number,
)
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
from app.models.salary_account import (
    SalaryAccount,
    SalaryAccountStatus,
)
from app.services.salary_accounts import (
    calculate_next_expected_salary_date,
)
from tests.conftest import TestingSessionLocal
from tests.test_onboarding import _create_user


def test_expected_salary_day_31_maps_to_february_end():
    result = calculate_next_expected_salary_date(
        31,
        date(2027, 2, 10),
    )

    assert result == date(2027, 2, 28)


def test_expected_salary_day_31_maps_to_leap_year_february_end():
    result = calculate_next_expected_salary_date(
        31,
        date(2028, 2, 10),
    )

    assert result == date(2028, 2, 29)


def test_expected_salary_date_moves_to_next_month_when_day_has_passed():
    result = calculate_next_expected_salary_date(
        15,
        date(2027, 3, 20),
    )

    assert result == date(2027, 4, 15)


def test_expected_salary_date_can_be_today():
    result = calculate_next_expected_salary_date(
        15,
        date(2027, 3, 15),
    )

    assert result == date(2027, 3, 15)


def test_salary_account_encryption_round_trip():
    account_number = "0123456789"

    encrypted = encrypt_salary_account_number(account_number)

    assert encrypted != account_number
    assert account_number not in encrypted
    assert decrypt_salary_account_number(encrypted) == account_number


def test_salary_account_not_integrated_by_default(client):
    _, headers = _create_user(
        email="salary-not-integrated@example.com",
    )

    response = client.get(
        "/api/v1/salary-account",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "not_integrated"
    assert data["provisionable"] is False
    assert data["account_number_masked"] is None


def test_salary_settings_can_be_created_and_retrieved(client):
    _, headers = _create_user(
        email="salary-settings@example.com",
    )

    update_response = client.put(
        "/api/v1/salary-account/settings",
        headers=headers,
        json={"expected_salary_day": 25},
    )

    assert update_response.status_code == 200

    update_data = update_response.json()

    assert update_data["expected_salary_day"] == 25
    assert update_data["next_expected_salary_date"] is not None

    get_response = client.get(
        "/api/v1/salary-account/settings",
        headers=headers,
    )

    assert get_response.status_code == 200
    assert get_response.json()["expected_salary_day"] == 25


def test_salary_settings_reject_invalid_day(client):
    _, headers = _create_user(
        email="salary-invalid-day@example.com",
    )

    response = client.put(
        "/api/v1/salary-account/settings",
        headers=headers,
        json={"expected_salary_day": 32},
    )

    assert response.status_code == 422


def test_salary_settings_reject_zero_day(client):
    _, headers = _create_user(
        email="salary-zero-day@example.com",
    )

    response = client.put(
        "/api/v1/salary-account/settings",
        headers=headers,
        json={"expected_salary_day": 0},
    )

    assert response.status_code == 422


def test_salary_account_response_only_returns_masked_number(client):
    user_id, headers = _create_user(
        email="salary-account-active@example.com",
    )

    encrypted_number = encrypt_salary_account_number("0123456789")

    db = TestingSessionLocal()

    try:
        account = SalaryAccount(
            user_id=user_id,
            provider_name="Test Provider",
            provider_account_reference="test-ref-001",
            bank_name="Test Bank",
            account_name="Ada Okafor",
            account_number_encrypted=encrypted_number,
            account_number_last4="6789",
            currency_code="NGN",
            status=SalaryAccountStatus.ACTIVE,
            provisioned_at=datetime.now(timezone.utc),
        )

        db.add(account)
        db.commit()

    finally:
        db.close()

    response = client.get(
        "/api/v1/salary-account",
        headers=headers,
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "active"
    assert data["bank_name"] == "Test Bank"
    assert data["account_number_masked"] == "******6789"

    # The API must never return the full account number.
    assert "0123456789" not in response.text
    assert "account_number_encrypted" not in response.text


def test_user_cannot_view_another_users_salary_account(client):
    first_user_id, _ = _create_user(
        email="salary-owner@example.com",
    )

    _, second_user_headers = _create_user(
        email="salary-other-user@example.com",
    )

    db = TestingSessionLocal()

    try:
        account = SalaryAccount(
            user_id=first_user_id,
            provider_name="Test Provider",
            provider_account_reference="owner-ref-001",
            bank_name="Owner Bank",
            account_name="Account Owner",
            account_number_encrypted=encrypt_salary_account_number(
                "1234567890"
            ),
            account_number_last4="7890",
            currency_code="NGN",
            status=SalaryAccountStatus.ACTIVE,
            provisioned_at=datetime.now(timezone.utc),
        )

        db.add(account)
        db.commit()

    finally:
        db.close()

    response = client.get(
        "/api/v1/salary-account",
        headers=second_user_headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "not_integrated"
    assert response.json()["account_number_masked"] is None

def test_salary_settings_are_isolated_between_users(client):
    _, first_user_headers = _create_user(
        email="salary-settings-owner@example.com",
    )

    _, second_user_headers = _create_user(
        email="salary-settings-other@example.com",
    )

    update_response = client.put(
        "/api/v1/salary-account/settings",
        headers=first_user_headers,
        json={"expected_salary_day": 20},
    )

    assert update_response.status_code == 200

    second_user_response = client.get(
        "/api/v1/salary-account/settings",
        headers=second_user_headers,
    )

    assert second_user_response.status_code == 200
    assert second_user_response.json()["expected_salary_day"] is None


def test_active_salary_account_requires_complete_details(client):
    user_id, _ = _create_user(
        email="salary-invalid-active@example.com",
    )

    db = TestingSessionLocal()

    try:
        account = SalaryAccount(
            user_id=user_id,
            status=SalaryAccountStatus.ACTIVE,
        )

        db.add(account)

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_user_cannot_have_multiple_open_salary_accounts(client):
    user_id, _ = _create_user(
        email="salary-multiple-open@example.com",
    )

    db = TestingSessionLocal()

    try:
        first_account = SalaryAccount(
            user_id=user_id,
            status=SalaryAccountStatus.PENDING,
        )

        second_account = SalaryAccount(
            user_id=user_id,
            status=SalaryAccountStatus.PENDING,
        )

        db.add(first_account)
        db.commit()

        db.add(second_account)

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()


def test_salary_account_endpoints_require_authentication(client):
    account_response = client.get(
        "/api/v1/salary-account",
    )

    settings_response = client.get(
        "/api/v1/salary-account/settings",
    )

    update_response = client.put(
        "/api/v1/salary-account/settings",
        json={"expected_salary_day": 25},
    )
    clear_response = client.delete("/api/v1/salary-account/settings")
    summary_response = client.get(
        "/api/v1/salary-account/financial-summary",
    )
    receipts_response = client.get(
        "/api/v1/salary-account/receipts",
    )

    assert account_response.status_code == 401
    assert settings_response.status_code == 401
    assert update_response.status_code == 401
    assert clear_response.status_code == 401
    assert summary_response.status_code == 401
    assert receipts_response.status_code == 401

def test_provisioning_endpoint_returns_409_for_second_pending_request(
    client,
    monkeypatch,
):
    _, headers = _create_user(
        email="salary-api-pending-conflict@example.com",
    )

    monkeypatch.setattr(
        salary_provisioning,
        "enforce_eligibility",
        lambda **kwargs: None,
    )

    calls = {"count": 0}

    class FakeProvider:
        provider_name = "test_provider"
        def request_salary_account(self, request):
            calls["count"] += 1

            return SalaryAccountProviderResult(
                provider_name="test_provider",
                status=ProviderProvisioningStatus.PENDING,
                provider_request_reference="api-pending-reference",
            )

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    first_response = client.post(
        "/api/v1/salary-account/provisioning-requests",
        headers={
            **headers,
            "Idempotency-Key": "api-pending-request-001",
        },
    )

    assert first_response.status_code == 202
    assert first_response.json()["status"] == (
        SalaryProvisioningStatus.PENDING.value
    )

    second_response = client.post(
        "/api/v1/salary-account/provisioning-requests",
        headers={
            **headers,
            "Idempotency-Key": "api-different-request-001",
        },
    )

    assert second_response.status_code == 409
    assert "already pending" in second_response.json()["detail"].lower()
    assert calls["count"] == 1


def _create_salary_ledger_context(db, user_id, *, suffix):
    salary_account = SalaryAccount(
        user_id=user_id,
        provider_name="Test Provider",
        provider_account_reference=f"summary-ref-{suffix}",
        bank_name="Test Bank",
        account_name="Test User",
        account_number_encrypted=encrypt_salary_account_number("0123456789"),
        account_number_last4="6789",
        currency_code="NGN",
        status=SalaryAccountStatus.ACTIVE,
        provisioned_at=datetime.now(timezone.utc),
    )
    db.add(salary_account)
    db.flush()

    ledger_account = LedgerAccount(
        account_code=f"salary-summary-{suffix}",
        name="Customer Salary",
        scope=LedgerAccountScope.USER,
        account_type=LedgerAccountType.CUSTOMER_SALARY,
        normal_balance=LedgerNormalBalance.CREDIT,
        currency_code="NGN",
        user_id=user_id,
        salary_account_id=salary_account.id,
    )
    db.add(ledger_account)
    db.flush()
    return salary_account, ledger_account


def _add_salary_receipt(
    db,
    *,
    user_id,
    ledger_account,
    reference,
    amount_minor,
    status,
):
    transaction = JournalTransaction(
        transaction_reference=reference,
        transaction_type=JournalTransactionType.SALARY_RECEIPT,
        status=status,
        currency_code="NGN",
        description="Salary receipt test",
        idempotency_scope=f"salary-test:{reference}",
        idempotency_key=reference,
        user_id=user_id,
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
            ledger_account_id=ledger_account.id,
            line_number=1,
            direction=LedgerEntryDirection.CREDIT,
            amount_minor=amount_minor,
            currency_code="NGN",
        )
    )
    db.flush()
    return transaction


def test_salary_financial_summary_uses_posted_ledger_entries_only(client):
    user_id, headers = _create_user(
        email="salary-financial-summary@example.com",
    )
    db = TestingSessionLocal()
    try:
        _, salary_ledger = _create_salary_ledger_context(
            db, user_id, suffix="summary-001"
        )
        _add_salary_receipt(
            db,
            user_id=user_id,
            ledger_account=salary_ledger,
            reference="SALARY-SUMMARY-POSTED",
            amount_minor=100000,
            status=JournalTransactionStatus.POSTED,
        )
        allocation = JournalTransaction(
            transaction_reference="SALARY-SUMMARY-ALLOCATION",
            transaction_type=JournalTransactionType.WALLET_ALLOCATION,
            status=JournalTransactionStatus.POSTED,
            currency_code="NGN",
            description="Salary allocation to Wallet",
            idempotency_scope="salary-summary-allocation",
            idempotency_key="salary-summary-allocation",
            user_id=user_id,
            posted_at=datetime.now(timezone.utc),
        )
        db.add(allocation)
        db.flush()
        db.add(
            LedgerEntry(
                journal_transaction_id=allocation.id,
                ledger_account_id=salary_ledger.id,
                line_number=1,
                direction=LedgerEntryDirection.DEBIT,
                amount_minor=25000,
                currency_code="NGN",
            )
        )
        _add_salary_receipt(
            db,
            user_id=user_id,
            ledger_account=salary_ledger,
            reference="SALARY-SUMMARY-PENDING",
            amount_minor=90000,
            status=JournalTransactionStatus.PENDING,
        )
        db.commit()
    finally:
        db.close()

    response = client.get(
        "/api/v1/salary-account/financial-summary",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["account_status"] == "active"
    assert data["currency_code"] == "NGN"
    assert data["balance_minor"] == 75000
    assert data["balance_status"] == "available"
    assert data["total_received_minor"] == 100000
    assert data["receipt_count"] == 1


def test_salary_receipt_history_shows_pending_without_counting_it_as_received(
    client,
):
    user_id, headers = _create_user(
        email="salary-receipt-history@example.com",
    )
    db = TestingSessionLocal()
    try:
        _, salary_ledger = _create_salary_ledger_context(
            db, user_id, suffix="receipts-001"
        )
        posted = _add_salary_receipt(
            db,
            user_id=user_id,
            ledger_account=salary_ledger,
            reference="SALARY-HISTORY-POSTED",
            amount_minor=125000,
            status=JournalTransactionStatus.POSTED,
        )
        pending = _add_salary_receipt(
            db,
            user_id=user_id,
            ledger_account=salary_ledger,
            reference="SALARY-HISTORY-PENDING",
            amount_minor=75000,
            status=JournalTransactionStatus.PENDING,
        )
        db.commit()
    finally:
        db.close()

    response = client.get(
        "/api/v1/salary-account/receipts",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()
    assert {item["id"] for item in data} == {posted.id, pending.id}
    pending_item = next(item for item in data if item["id"] == pending.id)
    assert pending_item["status"] == "pending"
    assert pending_item["amount_minor"] == 75000

    posted_response = client.get(
        "/api/v1/salary-account/receipts",
        headers=headers,
        params={"transaction_status": "posted"},
    )
    assert posted_response.status_code == 200
    assert [item["id"] for item in posted_response.json()] == [posted.id]


def test_salary_financial_summary_is_user_scoped(client):
    owner_id, _ = _create_user(
        email="salary-summary-owner@example.com",
    )
    _, other_headers = _create_user(
        email="salary-summary-other@example.com",
    )
    db = TestingSessionLocal()
    try:
        _, salary_ledger = _create_salary_ledger_context(
            db, owner_id, suffix="owner-private"
        )
        _add_salary_receipt(
            db,
            user_id=owner_id,
            ledger_account=salary_ledger,
            reference="SALARY-PRIVATE-OWNER",
            amount_minor=500000,
            status=JournalTransactionStatus.POSTED,
        )
        db.commit()
    finally:
        db.close()

    summary_response = client.get(
        "/api/v1/salary-account/financial-summary",
        headers=other_headers,
    )
    receipts_response = client.get(
        "/api/v1/salary-account/receipts",
        headers=other_headers,
    )

    assert summary_response.status_code == 200
    assert summary_response.json()["account_status"] == "not_integrated"
    assert summary_response.json()["balance_minor"] == 0
    assert receipts_response.status_code == 200
    assert receipts_response.json() == []



def test_salary_settings_can_be_cleared_without_financial_side_effects(client):
    _, headers = _create_user(
        email="salary-settings-clear@example.com",
    )

    saved = client.put(
        "/api/v1/salary-account/settings",
        headers=headers,
        json={"expected_salary_day": 31},
    )
    assert saved.status_code == 200
    assert saved.json()["expected_salary_day"] == 31

    cleared = client.delete(
        "/api/v1/salary-account/settings",
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["expected_salary_day"] is None
    assert cleared.json()["next_expected_salary_date"] is None
    assert "does not confirm salary receipt" in cleared.json()["message"]

    retrieved = client.get(
        "/api/v1/salary-account/settings",
        headers=headers,
    )
    assert retrieved.status_code == 200
    assert retrieved.json()["expected_salary_day"] is None


def test_clearing_salary_settings_is_scoped_to_authenticated_user(client):
    _, owner_headers = _create_user(
        email="salary-settings-clear-owner@example.com",
    )
    _, other_headers = _create_user(
        email="salary-settings-clear-other@example.com",
    )

    owner_saved = client.put(
        "/api/v1/salary-account/settings",
        headers=owner_headers,
        json={"expected_salary_day": 12},
    )
    other_saved = client.put(
        "/api/v1/salary-account/settings",
        headers=other_headers,
        json={"expected_salary_day": 27},
    )
    assert owner_saved.status_code == 200
    assert other_saved.status_code == 200

    cleared = client.delete(
        "/api/v1/salary-account/settings",
        headers=owner_headers,
    )
    assert cleared.status_code == 200

    owner_after = client.get(
        "/api/v1/salary-account/settings",
        headers=owner_headers,
    )
    other_after = client.get(
        "/api/v1/salary-account/settings",
        headers=other_headers,
    )
    assert owner_after.json()["expected_salary_day"] is None
    assert other_after.json()["expected_salary_day"] == 27


def test_clearing_salary_settings_requires_authentication(client):
    response = client.delete("/api/v1/salary-account/settings")
    assert response.status_code == 401
