import base64
import hashlib
import hmac
import struct
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.core.security import hash_password
from app.models.admin import AdminAuditLog, AdminUser
from app.services.admin_security import encrypt_totp_secret, verify_totp
from tests.conftest import TestingSessionLocal


def _code(secret: str, timestamp: int) -> str:
    key = base64.b32decode(secret + "=" * ((8 - len(secret) % 8) % 8))
    counter = timestamp // 30
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def _create_admin(role="operations"):
    db = TestingSessionLocal()
    try:
        secret = "JBSWY3DPEHPK3PXP"
        admin = AdminUser(
            email="ops@example.test",
            password_hash=hash_password("a-very-long-test-password"),
            role=role,
            totp_secret_encrypted=encrypt_totp_secret(secret),
            is_active=True,
        )
        db.add(admin)
        db.commit()
        return secret
    finally:
        db.close()


def test_totp_verification_accepts_current_code_and_rejects_replay_shape():
    secret = "JBSWY3DPEHPK3PXP"
    timestamp = 1_800_000_000
    code = _code(secret, timestamp)
    assert verify_totp(secret, code, now=timestamp) == timestamp // 30
    assert verify_totp(secret, "000000", now=timestamp) is None


def test_admin_login_requires_password_and_totp_and_creates_audit():
    secret = _create_admin()
    now = int(datetime.now(timezone.utc).timestamp())
    code = _code(secret, now)
    with TestClient(__import__("app.main", fromlist=["app"]).app) as client:
        response = client.post(
            "/api/v1/admin/auth/login",
            json={"email": "ops@example.test", "password": "a-very-long-test-password", "totp_code": code},
        )
    assert response.status_code == 200
    assert response.json()["role"] == "operations"
    db = TestingSessionLocal()
    try:
        assert db.query(AdminAuditLog).filter_by(action="admin.login", outcome="success").count() == 1
    finally:
        db.close()


def test_customer_access_token_cannot_access_admin_operations():
    from app.main import app
    with TestClient(app) as client:
        response = client.get("/api/v1/admin/operations/overview")
    assert response.status_code == 401


def test_admin_role_is_checked_server_side():
    _create_admin(role="support_read_only")
    now = int(datetime.now(timezone.utc).timestamp())
    code = _code("JBSWY3DPEHPK3PXP", now)
    from app.main import app
    with TestClient(app) as client:
        login = client.post(
            "/api/v1/admin/auth/login",
            json={"email": "ops@example.test", "password": "a-very-long-test-password", "totp_code": code},
        )
        assert login.status_code == 200
        token = login.json()["access_token"]
        response = client.get(
            "/api/v1/admin/audit-logs",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 403


def test_admin_logout_revokes_session_immediately():
    _create_admin()
    now = int(datetime.now(timezone.utc).timestamp())
    code = _code("JBSWY3DPEHPK3PXP", now)
    from app.main import app
    with TestClient(app) as client:
        login = client.post(
            "/api/v1/admin/auth/login",
            json={"email": "ops@example.test", "password": "a-very-long-test-password", "totp_code": code},
        )
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        logout = client.post("/api/v1/admin/auth/logout", headers=headers)
        after = client.get("/api/v1/admin/operations/overview", headers=headers)
    assert logout.status_code == 200
    assert after.status_code == 401


def test_compliance_role_can_read_paginated_audit_logs():
    _create_admin(role="compliance")
    now = int(datetime.now(timezone.utc).timestamp())
    code = _code("JBSWY3DPEHPK3PXP", now)
    from app.main import app
    with TestClient(app) as client:
        login = client.post(
            "/api/v1/admin/auth/login",
            json={"email": "ops@example.test", "password": "a-very-long-test-password", "totp_code": code},
        )
        token = login.json()["access_token"]
        response = client.get(
            "/api/v1/admin/audit-logs?limit=10&offset=0",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 200
    assert response.json()["limit"] == 10


def test_totp_code_cannot_be_reused_for_second_admin_login():
    _create_admin()
    now = int(datetime.now(timezone.utc).timestamp())
    code = _code("JBSWY3DPEHPK3PXP", now)
    from app.main import app
    with TestClient(app) as client:
        payload = {"email": "ops@example.test", "password": "a-very-long-test-password", "totp_code": code}
        first = client.post("/api/v1/admin/auth/login", json=payload)
        second = client.post("/api/v1/admin/auth/login", json=payload)
    assert first.status_code == 200
    assert second.status_code == 401


def test_five_failed_admin_logins_trigger_temporary_lockout():
    _create_admin()
    from app.main import app
    with TestClient(app) as client:
        payload = {"email": "ops@example.test", "password": "incorrect-password", "totp_code": "000000"}
        statuses = [
            client.post("/api/v1/admin/auth/login", json=payload).status_code
            for _ in range(5)
        ]
        locked = client.post("/api/v1/admin/auth/login", json=payload)
    assert statuses == [401, 401, 401, 401, 401]
    assert locked.status_code == 429


def test_admin_audit_records_reject_orm_updates():
    from app.models.admin import AdminAuditLog
    db = TestingSessionLocal()
    try:
        record = AdminAuditLog(
            action="test.action",
            purpose_code="test",
            outcome="success",
        )
        db.add(record)
        db.commit()
        record.outcome = "tampered"
        import pytest
        with pytest.raises(ValueError, match="append-only"):
            db.commit()
        db.rollback()
    finally:
        db.close()


def test_admin_refresh_rotation_and_reuse_revokes_session_family():
    _create_admin()
    now = int(datetime.now(timezone.utc).timestamp())
    code = _code("JBSWY3DPEHPK3PXP", now)
    from app.main import app
    with TestClient(app) as client:
        login = client.post(
            "/api/v1/admin/auth/login",
            json={"email": "ops@example.test", "password": "a-very-long-test-password", "totp_code": code},
        )
        assert login.status_code == 200
        old_refresh = login.json()["refresh_token"]
        rotated = client.post(
            "/api/v1/admin/auth/refresh",
            json={"refresh_token": old_refresh},
        )
        assert rotated.status_code == 200
        new_refresh = rotated.json()["refresh_token"]
        replay = client.post(
            "/api/v1/admin/auth/refresh",
            json={"refresh_token": old_refresh},
        )
        after_replay = client.post(
            "/api/v1/admin/auth/refresh",
            json={"refresh_token": new_refresh},
        )
    assert new_refresh != old_refresh
    assert replay.status_code == 401
    assert after_replay.status_code == 401
