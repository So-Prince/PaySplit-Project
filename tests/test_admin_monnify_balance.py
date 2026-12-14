import base64
import hashlib
import hmac
import struct
from datetime import datetime, timezone

from app.core.security import hash_password
from app.core.config import settings
from app.models.admin import AdminAuditLog, AdminUser
from app.services.admin_security import encrypt_totp_secret
from tests.conftest import TestingSessionLocal


def _totp(secret: str, timestamp: int) -> str:
    key = base64.b32decode(secret + "=" * ((8 - len(secret) % 8) % 8))
    counter = timestamp // 30
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def _admin_token(client, role="operations"):
    secret = "JBSWY3DPEHPK3PXP"
    db = TestingSessionLocal()
    try:
        db.add(AdminUser(
            email="balance-ops@example.com",
            password_hash=hash_password("a-very-long-test-password"),
            role=role,
            totp_secret_encrypted=encrypt_totp_secret(secret),
            is_active=True,
        ))
        db.commit()
    finally:
        db.close()

    login = client.post(
        "/api/v1/admin/auth/login",
        json={
            "email": "balance-ops@example.com",
            "password": "a-very-long-test-password",
            "totp_code": _totp(secret, int(datetime.now(timezone.utc).timestamp())),
        },
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def _enable_sandbox_balance_config(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "staging")
    monkeypatch.setattr(settings, "monnify_env", "sandbox")
    monkeypatch.setattr(settings, "monnify_base_url", "https://sandbox.monnify.com")
    monkeypatch.setattr(settings, "payout_provider", "monnify")
    monkeypatch.setattr(settings, "monnify_disbursement_account_number", "1234567890")


def test_admin_can_read_monnify_sandbox_wallet_balance_without_dispatch(client, monkeypatch):
    _enable_sandbox_balance_config(monkeypatch)
    from app.services import payout_providers

    class FakeProvider:
        closed = False

        def get_balance_minor(self, *, currency_code):
            assert currency_code == "NGN"
            return 123456

        def close(self):
            self.closed = True

    fake = FakeProvider()
    monkeypatch.setattr(payout_providers, "get_payout_provider", lambda: fake)
    monkeypatch.setattr(settings, "payout_sandbox_dispatch_enabled", False)
    monkeypatch.setattr(settings, "payout_live_enabled", False)
    monkeypatch.setattr(settings, "payout_funding_confirmed", False)

    token = _admin_token(client)
    response = client.get(
        "/api/v1/admin/operations/monnify-wallet-balance",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["provider"] == "monnify"
    assert response.json()["environment"] == "sandbox"
    assert response.json()["currency_code"] == "NGN"
    assert response.json()["available_balance_minor"] == 123456
    assert response.json()["available_balance"] == "1234.56"
    assert response.json()["account_number_last4"] == "7890"
    assert response.json()["read_only"] is True
    assert fake.closed is True

    db = TestingSessionLocal()
    try:
        assert db.query(AdminAuditLog).filter_by(
            action="admin.operations.monnify_wallet_balance.read",
            outcome="success",
        ).count() == 1
    finally:
        db.close()


def test_support_read_only_admin_cannot_read_monnify_wallet_balance(client, monkeypatch):
    _enable_sandbox_balance_config(monkeypatch)
    token = _admin_token(client, role="support_read_only")
    response = client.get(
        "/api/v1/admin/operations/monnify-wallet-balance",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
