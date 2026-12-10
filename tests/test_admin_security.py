import base64
import hashlib
import hmac
import struct
from datetime import datetime, timezone

import pytest

from app.core.security import hash_password
from app.models.admin import AdminAuditLog, AdminUser
from app.services.admin_security import encrypt_totp_secret, verify_totp
from tests.conftest import TestingSessionLocal, get_auth_email_token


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
            email="ops@example.com",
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


def _login(client, code=None):
    if code is None:
        code = _code("JBSWY3DPEHPK3PXP", int(datetime.now(timezone.utc).timestamp()))
    return client.post(
        "/api/v1/admin/auth/login",
        json={
            "email": "ops@example.com",
            "password": "a-very-long-test-password",
            "totp_code": code,
        },
    )


def test_totp_verification_accepts_current_code_and_rejects_invalid_code():
    secret = "JBSWY3DPEHPK3PXP"
    timestamp = 1_800_000_000
    code = _code(secret, timestamp)
    assert verify_totp(secret, code, now=timestamp) == timestamp // 30
    assert verify_totp(secret, "000000", now=timestamp) is None


def test_admin_login_requires_password_and_totp_and_creates_audit(client):
    _create_admin()
    response = _login(client)
    assert response.status_code == 200
    assert response.json()["role"] == "operations"
    db = TestingSessionLocal()
    try:
        assert db.query(AdminAuditLog).filter_by(action="admin.login", outcome="success").count() == 1
    finally:
        db.close()


def test_customer_access_token_cannot_access_admin_operations(client):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "Test",
            "last_name": "Customer",
            "email": "customer@example.com",
            "password": "a-very-long-customer-password",
            "confirm_password": "a-very-long-customer-password",
        },
    )
    assert registration.status_code == 201
    verification_token = get_auth_email_token("customer@example.com", "email_verification")
    verified = client.post("/api/v1/auth/verify-email", json={"token": verification_token})
    assert verified.status_code == 200
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "customer@example.com", "password": "a-very-long-customer-password"},
    )
    assert login.status_code == 200
    customer_token = login.json()["access_token"]
    response = client.get(
        "/api/v1/admin/operations/overview",
        headers={"Authorization": f"Bearer {customer_token}"},
    )
    assert response.status_code == 401


def test_admin_role_is_checked_server_side(client):
    _create_admin(role="support_read_only")
    login = _login(client)
    assert login.status_code == 200
    token = login.json()["access_token"]
    response = client.get(
        "/api/v1/admin/audit-logs",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403


def test_admin_logout_revokes_session_immediately(client):
    _create_admin()
    login = _login(client)
    assert login.status_code == 200
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    logout = client.post("/api/v1/admin/auth/logout", headers=headers)
    after = client.get("/api/v1/admin/operations/overview", headers=headers)
    assert logout.status_code == 200
    assert after.status_code == 401


def test_compliance_role_can_read_paginated_audit_logs(client):
    _create_admin(role="compliance")
    login = _login(client)
    assert login.status_code == 200
    token = login.json()["access_token"]
    response = client.get(
        "/api/v1/admin/audit-logs?limit=10&offset=0",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["limit"] == 10


def test_totp_code_cannot_be_reused_for_second_admin_login(client):
    _create_admin()
    code = _code("JBSWY3DPEHPK3PXP", int(datetime.now(timezone.utc).timestamp()))
    first = _login(client, code)
    second = _login(client, code)
    assert first.status_code == 200
    assert second.status_code == 401


def test_five_failed_admin_logins_trigger_temporary_lockout(client):
    _create_admin()
    payload = {
        "email": "ops@example.com",
        "password": "incorrect-password",
        "totp_code": "000000",
    }
    statuses = [
        client.post("/api/v1/admin/auth/login", json=payload).status_code
        for _ in range(5)
    ]
    locked = client.post("/api/v1/admin/auth/login", json=payload)
    assert statuses == [401, 401, 401, 401, 401]
    assert locked.status_code == 429


def test_admin_audit_records_reject_orm_updates():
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
        with pytest.raises(ValueError, match="append-only"):
            db.commit()
        db.rollback()
    finally:
        db.close()


def test_admin_refresh_rotation_and_reuse_revokes_session_family(client):
    _create_admin()
    login = _login(client)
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


def test_operations_role_can_read_bounded_payout_and_reconciliation_queues(client):
    _create_admin(role="operations")
    login = _login(client)
    assert login.status_code == 200
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    payouts = client.get("/api/v1/admin/operations/payouts?limit=10&offset=0", headers=headers)
    exceptions = client.get(
        "/api/v1/admin/operations/reconciliation-exceptions?limit=10&offset=0",
        headers=headers,
    )
    invalid_filter = client.get(
        "/api/v1/admin/operations/payouts?status=not-a-status",
        headers=headers,
    )
    assert payouts.status_code == 200
    assert payouts.json() == {"items": [], "limit": 10, "offset": 0}
    assert exceptions.status_code == 200
    assert exceptions.json() == {"items": [], "limit": 10, "offset": 0}
    assert invalid_filter.status_code == 422


def test_support_read_only_role_cannot_access_payout_operations(client):
    _create_admin(role="support_read_only")
    login = _login(client)
    token = login.json()["access_token"]
    response = client.get(
        "/api/v1/admin/operations/payouts",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403


def test_admin_api_ip_quota_covers_read_routes(client, monkeypatch):
    # Isolate the router dependency from the fixed-window clock and shared
    # database state; rate_limiting has separate persistence/threshold tests.
    from app.services import rate_limiting

    calls = {"admin_api": 0}

    def fake_consume_rate_limit(db, *, policy, client_host, limit, window_seconds, now=None):
        if policy == "admin_api":
            calls["admin_api"] += 1
            return calls["admin_api"] <= 120, 30
        return True, 30

    monkeypatch.setattr(rate_limiting, "consume_rate_limit", fake_consume_rate_limit)
    responses = [
        client.get("/api/v1/admin/operations/overview")
        for _ in range(121)
    ]
    assert calls["admin_api"] == 121
    assert all(response.status_code == 401 for response in responses[:120])
    assert responses[120].status_code == 429
    assert int(responses[120].headers["Retry-After"]) == 30


def test_unknown_admin_login_is_audited_without_storing_submitted_email(client):
    submitted_email = "nonexistent-admin-privacy@example.com"
    response = client.post(
        "/api/v1/admin/auth/login",
        headers={"X-Request-ID": "unknown-admin-login-privacy-test"},
        json={
            "email": submitted_email,
            "password": "incorrect-password",
            "totp_code": "000000",
        },
    )
    assert response.status_code == 401
    db = TestingSessionLocal()
    try:
        record = db.query(AdminAuditLog).filter_by(
            action="admin.login.failed",
            request_id="unknown-admin-login-privacy-test",
        ).one()
        assert record.admin_id is None
        assert record.metadata_json == {"account_match": False}
        assert submitted_email not in str(record.metadata_json)
    finally:
        db.close()


def test_admin_network_allowlist_supports_ipv4_and_ipv6_and_denies_outside():
    from app.api.v1.endpoints.admin import _admin_network_allowed

    assert _admin_network_allowed("203.0.113.12", "203.0.113.0/24")
    assert _admin_network_allowed("2001:db8::10", "2001:db8::/32")
    assert not _admin_network_allowed("198.51.100.20", "203.0.113.0/24")
    assert not _admin_network_allowed("not-an-ip", "203.0.113.0/24")
    assert not _admin_network_allowed(None, "203.0.113.0/24")
    assert _admin_network_allowed("198.51.100.20", "")


def test_admin_network_allowlist_blocks_login_before_authentication(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "admin_allowed_cidrs", "203.0.113.0/24")
    response = client.post(
        "/api/v1/admin/auth/login",
        json={
            "email": "ops@example.com",
            "password": "incorrect-password",
            "totp_code": "000000",
        },
    )
    assert response.status_code == 403
