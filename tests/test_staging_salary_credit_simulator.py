import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core.config import settings
from app.models.admin import AdminUser, AdminAuditLog
from app.models.journal import JournalTransaction, JournalTransactionType
from app.models.payment_event import IncomingPaymentEvent, PaymentEventStatus
from app.models.split_execution import SplitExecution
from app.api.v1.endpoints.admin import (
    StagingSalaryCreditRequest,
    create_staging_salary_credit,
)
from tests.conftest import TestingSessionLocal
from tests.test_incoming_payments import make_owner


def _request():
    return Request({
        "type": "http",
        "method": "POST",
        "path": "/api/v1/admin/sandbox/salary-credits",
        "headers": [],
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 12345),
        "scheme": "http",
    })


def _admin(db):
    admin = AdminUser(
        email="staging-ops@example.com",
        password_hash="not-used-in-direct-route-test",
        role="operations",
        totp_secret_encrypted="not-used-in-direct-route-test",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


def _enable_staging_simulator(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "staging_salary_credit_simulation_enabled", True)
    monkeypatch.setattr(settings, "payout_sandbox_dispatch_enabled", False)
    monkeypatch.setattr(settings, "payout_live_enabled", False)
    monkeypatch.setattr(settings, "payout_funding_confirmed", False)


def test_staging_simulator_posts_salary_through_existing_ledger_and_split_engine(monkeypatch):
    _enable_staging_simulator(monkeypatch)
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        admin = _admin(db)
        result = create_staging_salary_credit(
            StagingSalaryCreditRequest(
                user_id=user.id,
                amount_minor=25_000_000,
                simulation_reference="STAGING-SALARY-001",
            ),
            _request(),
            admin,
            db,
            None,
        )
        assert result["simulated"] is True
        assert result["processing_status"] == "posted"
        assert result["amount_minor"] == 25_000_000
        assert result["external_payout_dispatch"] is False

        receipts = db.query(JournalTransaction).filter(
            JournalTransaction.user_id == user.id,
            JournalTransaction.transaction_type == JournalTransactionType.SALARY_RECEIPT,
        ).all()
        assert len(receipts) == 1
        assert receipts[0].status.value == "posted"
        assert db.query(SplitExecution).filter(
            SplitExecution.salary_receipt_transaction_id == receipts[0].id
        ).count() == 1
        assert result["split_execution"]["original_salary_minor"] == 25_000_000

        events = db.query(IncomingPaymentEvent).filter(
            IncomingPaymentEvent.provider_name == "paysplit_staging_simulator"
        ).all()
        assert len(events) == 1
        assert events[0].processing_status == PaymentEventStatus.POSTED
        audits = db.query(AdminAuditLog).filter(
            AdminAuditLog.action == "admin.staging.salary_credit.simulated"
        ).all()
        assert len(audits) == 1
        assert audits[0].metadata_json["simulated"] is True
    finally:
        db.close()


def test_staging_simulator_rejects_reused_reference_without_second_credit(monkeypatch):
    _enable_staging_simulator(monkeypatch)
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        admin = _admin(db)
        payload = StagingSalaryCreditRequest(
            user_id=user.id,
            amount_minor=25_000_000,
            simulation_reference="STAGING-SALARY-002",
        )
        create_staging_salary_credit(payload, _request(), admin, db, None)
        with pytest.raises(HTTPException) as error:
            create_staging_salary_credit(payload, _request(), admin, db, None)
        assert error.value.status_code == 409
        assert db.query(JournalTransaction).filter(
            JournalTransaction.user_id == user.id,
            JournalTransaction.transaction_type == JournalTransactionType.SALARY_RECEIPT,
        ).count() == 1
    finally:
        db.close()


def test_staging_simulator_is_not_available_outside_staging(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "staging_salary_credit_simulation_enabled", True)
    monkeypatch.setattr(settings, "payout_sandbox_dispatch_enabled", False)
    monkeypatch.setattr(settings, "payout_live_enabled", False)
    monkeypatch.setattr(settings, "payout_funding_confirmed", False)
    db = TestingSessionLocal()
    try:
        admin = _admin(db)
        with pytest.raises(HTTPException) as error:
            create_staging_salary_credit(
                StagingSalaryCreditRequest(
                    user_id=1,
                    amount_minor=25_000_000,
                    simulation_reference="STAGING-SALARY-003",
                ),
                _request(),
                admin,
                db,
                None,
            )
        assert error.value.status_code == 404
    finally:
        db.close()
