from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from app.core.config import settings
from app.models.payout import PayoutTransfer
from app.services.payout_providers import ProviderTransfer
from app.services.payout_reservations import reserve_beneficiary_payout
from app.api.v1.endpoints.admin import resend_monnify_payout_otp
from tests.conftest import TestingSessionLocal
from tests.test_payout_reservations import _prepared_payout


def _request():
    return Request({
        "type": "http", "method": "POST",
        "path": "/api/v1/admin/payouts/1/resend-monnify-otp",
        "headers": [], "query_string": b"",
        "server": ("testserver", 80), "client": ("127.0.0.1", 12345),
        "scheme": "http",
    })


def _enable_sandbox(monkeypatch):
    values = {
        "app_env": "staging",
        "monnify_env": "sandbox",
        "monnify_base_url": "https://sandbox.monnify.com",
        "payout_provider": "monnify",
        "payout_sandbox_dispatch_enabled": True,
        "payout_live_enabled": False,
        "payout_funding_confirmed": False,
    }
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value, raising=False)


def _create_payout(db):
    execution, allocation, beneficiary, salary_ledger = _prepared_payout(db)
    payout = reserve_beneficiary_payout(
        db, execution=execution, allocation=allocation,
        beneficiary=beneficiary, salary_ledger=salary_ledger,
    )
    db.commit()
    return payout


def test_resend_expired_otp_for_existing_pending_authorization(client, monkeypatch):
    _enable_sandbox(monkeypatch)
    from app.services import payout_providers

    db = TestingSessionLocal()
    try:
        payout = _create_payout(db)
        class FakeProvider:
            calls = 0
            closed = False

            def verify_transfer(self, *, reference):
                assert reference == payout.transfer_reference
                self.calls += 1
                return ProviderTransfer(
                    reference=reference, provider_code="MONNIFY-TEST",
                    status="otp", amount_minor=payout.amount_minor,
                    currency_code="NGN",
                )

            def resend_transfer_otp(self, *, reference):
                assert reference == payout.transfer_reference

            def close(self):
                self.closed = True

        fake = FakeProvider()
        monkeypatch.setattr(payout_providers, "get_payout_provider", lambda: fake)
        result = resend_monnify_payout_otp(
            payout_transfer_id=payout.id, request=_request(),
            admin=SimpleNamespace(id=1, role="super_admin"), db=db,
        )
        assert result["provider_status_before"] == "otp"
        assert result["provider_status_after"] == "otp"
        assert fake.calls == 2
        assert fake.closed is True
        assert db.get(PayoutTransfer, payout.id).status.value == "pending"
    finally:
        db.close()


def test_resend_rejects_pending_transfer_without_otp_state(client, monkeypatch):
    _enable_sandbox(monkeypatch)
    from app.services import payout_providers

    db = TestingSessionLocal()
    try:
        payout = _create_payout(db)
        class FakeProvider:
            def verify_transfer(self, *, reference):
                return ProviderTransfer(
                    reference=reference, provider_code="MONNIFY-TEST",
                    status="pending", amount_minor=payout.amount_minor,
                    currency_code="NGN",
                )
            def close(self):
                pass

        monkeypatch.setattr(
            payout_providers, "get_payout_provider", lambda: FakeProvider()
        )
        with pytest.raises(HTTPException) as error:
            resend_monnify_payout_otp(
                payout_transfer_id=payout.id, request=_request(),
                admin=SimpleNamespace(id=1, role="super_admin"), db=db,
            )
        assert error.value.status_code == 409
    finally:
        db.close()
