from types import SimpleNamespace

import pytest
from fastapi import Request
from sqlalchemy import select

from app.core.config import settings
from app.api.v1.endpoints.admin_sandbox_payouts import (
    RetrySkippedAllocationRequest,
    retry_dispatch_disabled_allocation,
)
from app.models.payout import OutboxEvent, PayoutTransfer
from app.models.split_execution import SplitAllocationStatus
from tests.test_payout_reservations import _prepared_payout
from tests.conftest import TestingSessionLocal


def _request():
    return Request({
        "type": "http",
        "method": "POST",
        "path": "/api/v1/admin/sandbox/split-allocations/1/retry",
        "headers": [],
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 12345),
        "scheme": "http",
    })


def _enable_sandbox(monkeypatch):
    values = {
        "app_env": "staging",
        "payout_sandbox_dispatch_enabled": True,
        "payout_provider": "monnify",
        "monnify_env": "sandbox",
        "monnify_base_url": "https://sandbox.monnify.com",
        "payout_live_enabled": False,
        "payout_funding_confirmed": False,
        "monnify_disbursement_account_number": "sandbox-account",
    }
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value, raising=False)


def test_recovery_reserves_existing_skipped_allocation_once(client, monkeypatch):
    _enable_sandbox(monkeypatch)
    db = TestingSessionLocal()
    try:
        execution, allocation, beneficiary, salary_ledger = _prepared_payout(db)
        allocation.skip_reason = "payout_dispatch_disabled"
        db.commit()

        result = retry_dispatch_disabled_allocation(
            allocation_id=allocation.id,
            payload=RetrySkippedAllocationRequest(confirm_sandbox_payout=True),
            request=_request(),
            idempotency_key=f"beneficiary-allocation:{allocation.id}",
            admin=SimpleNamespace(id=1, role="super_admin"),
            db=db,
        )

        assert result["status"] == "created"
        assert result["environment"] == "sandbox"
        assert result["idempotent_replay"] is False
        assert result["amount_minor"] == allocation.requested_minor

        saved_allocation = db.get(type(allocation), allocation.id)
        assert saved_allocation.status == SplitAllocationStatus.PENDING
        assert db.scalar(select(PayoutTransfer).where(
            PayoutTransfer.split_allocation_id == allocation.id
        )) is not None
        assert db.scalar(select(OutboxEvent).where(
            OutboxEvent.deduplication_key == f"payout:dispatch:{result['payout_transfer_id']}"
        )) is not None

        replay = retry_dispatch_disabled_allocation(
            allocation_id=allocation.id,
            payload=RetrySkippedAllocationRequest(confirm_sandbox_payout=True),
            request=_request(),
            idempotency_key=f"beneficiary-allocation:{allocation.id}",
            admin=SimpleNamespace(id=1, role="super_admin"),
            db=db,
        )
        assert replay["payout_transfer_id"] == result["payout_transfer_id"]
        assert replay["idempotent_replay"] is True
        assert db.query(PayoutTransfer).filter(
            PayoutTransfer.split_allocation_id == allocation.id
        ).count() == 1
    finally:
        db.close()


def test_recovery_rejects_other_skip_reasons(client, monkeypatch):
    _enable_sandbox(monkeypatch)
    db = TestingSessionLocal()
    try:
        execution, allocation, beneficiary, salary_ledger = _prepared_payout(db)
        allocation.skip_reason = "insufficient_available_funds"
        db.commit()

        from fastapi import HTTPException
        with pytest.raises(HTTPException) as error:
            retry_dispatch_disabled_allocation(
                allocation_id=allocation.id,
                payload=RetrySkippedAllocationRequest(confirm_sandbox_payout=True),
                request=_request(),
                idempotency_key=f"beneficiary-allocation:{allocation.id}",
                admin=SimpleNamespace(id=1, role="super_admin"),
                db=db,
            )
        assert error.value.status_code == 409
        assert db.query(PayoutTransfer).count() == 0
    finally:
        db.close()
