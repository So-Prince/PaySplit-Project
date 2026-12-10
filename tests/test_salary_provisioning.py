import pytest

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from sqlalchemy import func, select

from app.models.salary_account import SalaryAccount
from app.models.salary_provisioning import (
    SalaryProvisioningEvent,
    SalaryProvisioningEventStatus,
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from app.models.user import User
from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProviderResult,
)
from app.services import salary_provisioning
from tests.conftest import TestingSessionLocal
from tests.test_onboarding import _create_user


def _get_user(user_id):
    db = TestingSessionLocal()

    try:
        return db.get(User, user_id)

    finally:
        db.close()


def _pending_result():
    return SalaryAccountProviderResult(
        provider_name="test_provider",
        status=ProviderProvisioningStatus.PENDING,
        provider_request_reference="test-request-reference",
    )


def test_provisioning_request_is_created(client, monkeypatch):
    user_id, _ = _create_user(
        email="provision-create@example.com",
    )

    monkeypatch.setattr(
        salary_provisioning,
        "enforce_eligibility",
        lambda **kwargs: None,
    )

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: type(
            "FakeProvider",
            (),
            {
            "provider_name": "test_provider",
            "request_salary_account": (
            lambda self, request: _pending_result()
                ),
            },
        )(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        result = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="test-idempotency-key-001",
        )

        assert result.id is not None
        assert result.status == SalaryProvisioningStatus.PENDING
        assert result.provider_name == "test_provider"
        assert result.provider_request_reference == (
            "test-request-reference"
        )

    finally:
        db.close()


def test_same_idempotency_key_does_not_call_provider_twice(
    client,
    monkeypatch,
):
    user_id, _ = _create_user(
        email="provision-idempotent@example.com",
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
            return _pending_result()

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        first = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="same-idempotency-key-001",
        )

        second = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="same-idempotency-key-001",
        )

        assert first.id == second.id
        assert calls["count"] == 1

    finally:
        db.close()


def test_provider_success_does_not_activate_salary_account(
    client,
    monkeypatch,
):
    user_id, _ = _create_user(
        email="provision-success-not-active@example.com",
    )

    monkeypatch.setattr(
        salary_provisioning,
        "enforce_eligibility",
        lambda **kwargs: None,
    )

    class FakeProvider:
        provider_name = "test_provider"
        def request_salary_account(self, request):
            return SalaryAccountProviderResult(
                provider_name="test_provider",
                status=ProviderProvisioningStatus.SUCCEEDED,
                provider_request_reference="successful-provider-ref",
                provider_account_reference="account-ref",
                bank_name="Example Bank",
                account_name="Example User",
                account_number="1234567890",
            )

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        result = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="success-no-activation-001",
        )

        assert result.status == SalaryProvisioningStatus.PENDING

        account_count = db.scalar(
            select(func.count(SalaryAccount.id)).where(
                SalaryAccount.user_id == user_id
            )
        )

        assert account_count == 0

    finally:
        db.close()


def test_provider_failure_is_persisted(client, monkeypatch):
    user_id, _ = _create_user(
        email="provision-failed@example.com",
    )

    monkeypatch.setattr(
        salary_provisioning,
        "enforce_eligibility",
        lambda **kwargs: None,
    )

    class FakeProvider:
        provider_name = "test_provider"
        def request_salary_account(self, request):
            return SalaryAccountProviderResult(
                provider_name="test_provider",
                status=ProviderProvisioningStatus.FAILED,
                provider_request_reference="failed-provider-ref",
                failure_code="TEST_FAILURE",
                failure_message="Test provider failure.",
            )

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        result = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="failed-provider-key-001",
        )

        assert result.status == SalaryProvisioningStatus.FAILED
        assert result.failure_code == "TEST_FAILURE"
        assert result.completed_at is not None

    finally:
        db.close()


def test_provider_exception_is_treated_as_unknown_outcome(
    client,
    monkeypatch,
):
    user_id, _ = _create_user(
        email="provision-unknown@example.com",
    )

    monkeypatch.setattr(
        salary_provisioning,
        "enforce_eligibility",
        lambda **kwargs: None,
    )

    class FakeProvider:
        provider_name = "test_provider"
        def request_salary_account(self, request):
            raise TimeoutError("Provider timed out.")

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        result = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="unknown-provider-key-001",
        )

        assert result.status == SalaryProvisioningStatus.PENDING
        assert result.requires_reconciliation is True
        assert result.failure_code is None
        assert result.failure_message is None

    finally:
        db.close()


def test_simulated_event_is_ignored(client):
    user_id, _ = _create_user(
        email="provision-simulated-event@example.com",
    )

    db = TestingSessionLocal()

    try:
        event, created = (
            salary_provisioning.record_salary_provisioning_event(
                db,
                provider_name="paysplit_simulation",
                event_reference="sim-event-001",
                event_type="account.provisioned",
                is_simulated=True,
            )
        )

        assert created is True
        assert event.processing_status == (
            SalaryProvisioningEventStatus.IGNORED
        )
        assert event.processed_at is not None

    finally:
        db.close()


def test_duplicate_provider_event_is_not_inserted_twice(client):
    db = TestingSessionLocal()

    try:
        first, first_created = (
            salary_provisioning.record_salary_provisioning_event(
                db,
                provider_name="test_provider",
                event_reference="duplicate-event-001",
                event_type="account.pending",
            )
        )

        second, second_created = (
            salary_provisioning.record_salary_provisioning_event(
                db,
                provider_name="test_provider",
                event_reference="duplicate-event-001",
                event_type="account.pending",
            )
        )

        assert first_created is True
        assert second_created is False
        assert first.id == second.id

        count = db.scalar(
            select(func.count(SalaryProvisioningEvent.id)).where(
                SalaryProvisioningEvent.provider_name == "test_provider",
                SalaryProvisioningEvent.event_reference == (
                    "duplicate-event-001"
                ),
            )
        )

        assert count == 1

    finally:
        db.close()


def test_real_provider_event_remains_unprocessed(client):
    db = TestingSessionLocal()

    try:
        event, created = (
            salary_provisioning.record_salary_provisioning_event(
                db,
                provider_name="real_provider",
                event_reference="real-event-001",
                event_type="account.provisioned",
                is_simulated=False,
            )
        )

        assert created is True
        assert event.processing_status == (
            SalaryProvisioningEventStatus.RECEIVED
        )
        assert event.processed_at is None

    finally:
        db.close()


def test_user_cannot_retrieve_another_users_request(client, monkeypatch):
    first_user_id, _ = _create_user(
        email="provision-owner@example.com",
    )

    second_user_id, _ = _create_user(
        email="provision-other@example.com",
    )

    monkeypatch.setattr(
        salary_provisioning,
        "enforce_eligibility",
        lambda **kwargs: None,
    )

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: type(
            "FakeProvider",
            (),
            {
            "provider_name": "test_provider",
            "request_salary_account": (
            lambda self, request: _pending_result()
                ),
            },
        )(),
    )

    db = TestingSessionLocal()

    try:
        owner = db.get(User, first_user_id)

        request_record = (
            salary_provisioning.create_salary_provisioning_request(
                db=db,
                user=owner,
                idempotency_key="owner-request-key-001",
            )
        )

        result = salary_provisioning.get_provisioning_request(
            db=db,
            user_id=second_user_id,
            request_id=request_record.id,
        )

        assert result is None

    finally:
        db.close()

def test_different_idempotency_key_is_rejected_while_request_pending(
    client,
    monkeypatch,
):
    user_id, _ = _create_user(
        email="provision-pending-conflict@example.com",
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
            return _pending_result()

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        first = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="pending-request-key-001",
        )

        assert first.status == SalaryProvisioningStatus.PENDING

        with pytest.raises(HTTPException) as exc_info:
            salary_provisioning.create_salary_provisioning_request(
                db=db,
                user=user,
                idempotency_key="different-request-key-001",
            )

        assert exc_info.value.status_code == 409
        assert calls["count"] == 1

    finally:
        db.close()


def test_failed_request_allows_new_provisioning_attempt(
    client,
    monkeypatch,
):
    user_id, _ = _create_user(
        email="provision-failed-retry@example.com",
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

            if calls["count"] == 1:
                return SalaryAccountProviderResult(
                    provider_name="test_provider",
                    status=ProviderProvisioningStatus.FAILED,
                    provider_request_reference="failed-retry-ref",
                    failure_code="TEST_FAILURE",
                    failure_message="Simulated failure.",
                )

            return SalaryAccountProviderResult(
                provider_name="test_provider",
                status=ProviderProvisioningStatus.PENDING,
                provider_request_reference="new-pending-ref",
            )

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        first = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="failed-attempt-key-001",
        )

        assert first.status == SalaryProvisioningStatus.FAILED

        second = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="retry-attempt-key-001",
        )

        assert second.id != first.id
        assert second.status == SalaryProvisioningStatus.PENDING
        assert calls["count"] == 2

    finally:
        db.close()


def test_database_rejects_two_open_requests_for_same_user(
    client,
    monkeypatch,
):
    user_id, _ = _create_user(
        email="provision-database-constraint@example.com",
    )

    monkeypatch.setattr(
        salary_provisioning,
        "enforce_eligibility",
        lambda **kwargs: None,
    )

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: type(
            "FakeProvider",
            (),
            {
            "provider_name": "test_provider",
            "request_salary_account": (
            lambda self, request: _pending_result()
                ),
            },
        )(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        first = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="database-open-key-001",
        )

        assert first.status == SalaryProvisioningStatus.PENDING

        second = SalaryProvisioningRequest(
            user_id=user_id,
            idempotency_key="database-open-key-002",
            provider_name="test_provider",
            status=SalaryProvisioningStatus.PENDING,
            is_simulated=False,
            requested_at=salary_provisioning.utc_now(),
        )

        db.add(second)

        with pytest.raises(IntegrityError):
            db.commit()

        db.rollback()

    finally:
        db.close()

def test_currency_mismatch_requires_reconciliation_and_preserves_reference(
    client,
    monkeypatch,
):
    user_id, _ = _create_user(
        email="provision-currency-mismatch@example.com",
    )

    monkeypatch.setattr(
        salary_provisioning,
        "enforce_eligibility",
        lambda **kwargs: None,
    )

    class FakeProvider:
        provider_name = "test_provider"

        def request_salary_account(self, request):
            return SalaryAccountProviderResult(
                provider_name="test_provider",
                status=ProviderProvisioningStatus.PENDING,
                provider_request_reference="currency-mismatch-ref",
                currency_code="USD",
            )

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    db = TestingSessionLocal()

    try:
        user = db.get(User, user_id)

        result = salary_provisioning.create_salary_provisioning_request(
            db=db,
            user=user,
            idempotency_key="currency-mismatch-key-001",
        )

        assert result.status == SalaryProvisioningStatus.PENDING
        assert result.requires_reconciliation is True
        assert result.provider_name == "test_provider"
        assert result.provider_request_reference == (
            "currency-mismatch-ref"
        )

    finally:
        db.close()


@pytest.mark.parametrize(
    ("provider_status", "expected_status", "expected_reconciliation"),
    [
        ("Pending", SalaryProvisioningStatus.PENDING, True),
        ("Failed", SalaryProvisioningStatus.FAILED, False),
        ("Deallocated", SalaryProvisioningStatus.FAILED, False),
    ],
)
def test_hepaid_virtual_account_reconciliation_maps_provider_status(
    client, monkeypatch, provider_status, expected_status, expected_reconciliation
):
    user_id, _ = _create_user(
        email=f"hepaid-reconcile-{provider_status.lower()}@example.com",
    )
    monkeypatch.setattr(
        salary_provisioning.settings,
        "hepaid_balance_held_settlement_confirmed",
        True,
    )

    class FakeProvider:
        provider_name = "hepaid"

        def get_virtual_account(self, reference):
            assert reference == "hepaid-pending-reference"
            return type("VirtualAccount", (), {
                "reference": reference,
                "currency_code": "NGN",
                "status": provider_status,
                "accounts": (),
            })()

        def close(self):
            pass

    monkeypatch.setattr(
        salary_provisioning,
        "get_salary_account_provider",
        lambda: FakeProvider(),
    )

    db = TestingSessionLocal()
    try:
        request_record = SalaryProvisioningRequest(
            user_id=user_id,
            idempotency_key=f"hepaid-reconcile-key-{provider_status.lower()}",
            provider_name="hepaid",
            provider_request_reference="hepaid-pending-reference",
            status=SalaryProvisioningStatus.PENDING,
            requires_reconciliation=True,
            is_simulated=False,
        )
        db.add(request_record)
        db.commit()
        db.refresh(request_record)

        result = salary_provisioning.reconcile_hepaid_salary_provisioning_request(
            db, request_id=request_record.id
        )
        assert result.status == expected_status
        assert result.requires_reconciliation is expected_reconciliation
    finally:
        db.close()
