from sqlalchemy import select

from app.models.salary_account import SalaryAccount
from app.models.salary_provisioning import (
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from app.providers.salary_accounts.base import (
    ProviderProvisioningStatus,
    SalaryAccountProviderResult,
)
from app.services.salary_provisioning import reconcile_monnify_salary_provisioning_request
from tests.conftest import TestingSessionLocal
from tests.test_onboarding import _create_user


class FakeMonnifyReadback:
    provider_name = "monnify"

    def __init__(self, result):
        self.result = result

    def reconcile_reserved_account(self, reference, currency_code):
        assert reference == "ps_dva_reconcile_123"
        assert currency_code == "NGN"
        return self.result


def _create_pending_request(db, user_id):
    record = SalaryProvisioningRequest(
        user_id=user_id,
        idempotency_key="monnify-reconcile-idempotency",
        provider_name="monnify",
        provider_request_reference="ps_dva_reconcile_123",
        status=SalaryProvisioningStatus.PENDING,
        requires_reconciliation=True,
        is_simulated=False,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def test_uncertain_monnify_dva_is_activated_after_read_only_reconciliation(client, monkeypatch):
    monkeypatch.setattr(
        "app.services.salary_provisioning.encrypt_salary_account_number",
        lambda account_number: "encrypted-test-number",
    )
    user_id, _ = _create_user(email="monnify-reconcile-success@example.com")
    db = TestingSessionLocal()
    try:
        request_record = _create_pending_request(db, user_id)
        provider = FakeMonnifyReadback(SalaryAccountProviderResult(
            provider_name="monnify",
            status=ProviderProvisioningStatus.SUCCEEDED,
            provider_request_reference="ps_dva_reconcile_123",
            provider_account_reference="ps_dva_reconcile_123",
            bank_name="Monnify Sandbox Bank",
            account_name="Prince Test",
            account_number="1234567890",
            currency_code="NGN",
        ))
        result = reconcile_monnify_salary_provisioning_request(
            db,
            request_id=request_record.id,
            provider=provider,
        )
        assert result.status == SalaryProvisioningStatus.SUCCEEDED
        assert result.requires_reconciliation is False
        account = db.scalar(select(SalaryAccount).where(
            SalaryAccount.provider_name == "monnify",
            SalaryAccount.provider_account_reference == "ps_dva_reconcile_123",
        ))
        assert account is not None
        assert account.user_id == user_id
        assert account.account_number_last4 == "7890"
        assert account.account_number_encrypted != "1234567890"
    finally:
        db.close()


def test_monnify_reconciliation_without_account_details_stays_pending(client):
    user_id, _ = _create_user(email="monnify-reconcile-pending@example.com")
    db = TestingSessionLocal()
    try:
        request_record = _create_pending_request(db, user_id)
        result = reconcile_monnify_salary_provisioning_request(
            db,
            request_id=request_record.id,
            provider=FakeMonnifyReadback(None),
        )
        assert result.status == SalaryProvisioningStatus.PENDING
        assert result.requires_reconciliation is True
        assert db.scalar(select(SalaryAccount).where(
            SalaryAccount.provider_account_reference == "ps_dva_reconcile_123",
        )) is None
    finally:
        db.close()
