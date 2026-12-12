from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import struct

from app.core.security import hash_password, hash_token, verify_password
from app.models.admin import AdminPasswordResetToken, AdminRefreshToken, AdminSession, AdminUser
from app.models.payout import OutboxEvent
from app.services.admin_security import encrypt_totp_secret
from app.api.v1.endpoints import admin_account
from tests.conftest import TestingSessionLocal


TOTP_SECRET = "JBSWY3DPEHPK3PXP"


def _totp_code(secret: str, timestamp: int) -> str:
    key = base64.b32decode(secret + "=" * ((8 - len(secret) % 8) % 8))
    counter = timestamp // 30
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def _create_admin(email="admin-recovery@example.com"):
    db = TestingSessionLocal()
    try:
        admin = AdminUser(
            email=email,
            password_hash=hash_password("Current-admin-password-123"),
            role="operations",
            totp_secret_encrypted=encrypt_totp_secret(TOTP_SECRET),
            is_active=True,
        )
        db.add(admin)
        db.commit()
        return admin.id
    finally:
        db.close()


def _login(client, email="admin-recovery@example.com"):
    now = int(datetime.now(timezone.utc).timestamp())
    response = client.post(
        "/api/v1/admin/auth/login",
        json={
            "email": email,
            "password": "Current-admin-password-123",
            "totp_code": _totp_code(TOTP_SECRET, now),
        },
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def test_admin_profile_requires_admin_session_and_returns_read_only_identity(client):
    _create_admin()
    assert client.get("/api/v1/admin/profile").status_code == 401
    token = _login(client)
    response = client.get(
        "/api/v1/admin/profile",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["email"] == "admin-recovery@example.com"
    assert response.json()["role"] == "operations"
    assert "password_hash" not in response.text
    assert "totp_secret" not in response.text


def test_admin_forgot_password_uses_generic_response_and_queues_encrypted_token(client):
    _create_admin()
    existing = client.post(
        "/api/v1/admin/password/forgot",
        json={"email": "admin-recovery@example.com"},
    )
    missing = client.post(
        "/api/v1/admin/password/forgot",
        json={"email": "missing-admin@example.com"},
    )
    assert existing.status_code == 200
    assert missing.status_code == 200
    assert existing.json() == missing.json()

    db = TestingSessionLocal()
    try:
        token = db.query(AdminPasswordResetToken).one()
        event = db.query(OutboxEvent).filter_by(event_type="auth.email_requested").one()
        assert token.token_hash
        assert token.token_hash not in str(event.payload)
        assert event.payload["purpose"] == "admin_password_reset"
        assert event.payload["recipient"] == "admin-recovery@example.com"
        assert event.payload["encrypted_token"]
    finally:
        db.close()


def test_admin_password_reset_requires_valid_single_use_token_and_mfa(client, monkeypatch):
    admin_id = _create_admin()
    raw_token = "a-valid-admin-reset-token-that-is-long-enough"
    db = TestingSessionLocal()
    try:
        db.add(AdminPasswordResetToken(
            admin_id=admin_id,
            token_hash=hash_token(raw_token),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        ))
        session = AdminSession(
            admin_id=admin_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db.add(session)
        db.flush()
        db.add(AdminRefreshToken(
            admin_session_id=session.id,
            token_hash=hash_token("refresh-token-value-long-enough-for-test"),
            expires_at=session.expires_at,
        ))
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(admin_account, "verify_totp", lambda secret, code: 999999999999999)
    response = client.post(
        "/api/v1/admin/password/reset",
        json={
            "token": raw_token,
            "new_password": "New-admin-password-456",
            "totp_code": "123456",
        },
    )
    assert response.status_code == 200

    db = TestingSessionLocal()
    try:
        admin = db.get(AdminUser, admin_id)
        reset_token = db.query(AdminPasswordResetToken).one()
        session = db.query(AdminSession).one()
        refresh = db.query(AdminRefreshToken).one()
        assert verify_password("New-admin-password-456", admin.password_hash)
        assert reset_token.used_at is not None
        assert session.revoked_at is not None
        assert refresh.revoked_at is not None
    finally:
        db.close()

    replay = client.post(
        "/api/v1/admin/password/reset",
        json={
            "token": raw_token,
            "new_password": "Another-admin-password-789",
            "totp_code": "123456",
        },
    )
    assert replay.status_code == 400


def test_admin_password_change_requires_current_password_and_mfa(client, monkeypatch):
    admin_id = _create_admin()
    token = _login(client)
    monkeypatch.setattr(admin_account, "verify_totp", lambda secret, code: 999999999999999)
    response = client.post(
        "/api/v1/admin/password/change",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "current_password": "Current-admin-password-123",
            "new_password": "Changed-admin-password-789",
            "totp_code": "123456",
        },
    )
    assert response.status_code == 200
    db = TestingSessionLocal()
    try:
        admin = db.get(AdminUser, admin_id)
        assert verify_password("Changed-admin-password-789", admin.password_hash)
        assert db.query(AdminSession).filter_by(admin_id=admin_id, revoked_at=None).count() == 0
    finally:
        db.close()
