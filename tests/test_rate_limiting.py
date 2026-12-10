from sqlalchemy import select

from app.models.rate_limit import RateLimitBucket
from app.services.rate_limiting import consume_rate_limit
from tests.conftest import TestingSessionLocal


def test_rate_limit_allows_requests_up_to_limit_then_blocks():
    db = TestingSessionLocal()
    try:
        assert consume_rate_limit(
            db, policy="test-login", client_host="203.0.113.10",
            limit=2, window_seconds=60, now=120,
        ) == (True, 60)
        assert consume_rate_limit(
            db, policy="test-login", client_host="203.0.113.10",
            limit=2, window_seconds=60, now=121,
        ) == (True, 59)
        assert consume_rate_limit(
            db, policy="test-login", client_host="203.0.113.10",
            limit=2, window_seconds=60, now=122,
        ) == (False, 58)
    finally:
        db.close()


def test_rate_limit_counter_resets_on_new_window():
    db = TestingSessionLocal()
    try:
        consume_rate_limit(
            db, policy="test-login", client_host="203.0.113.11",
            limit=1, window_seconds=60, now=120,
        )
        assert consume_rate_limit(
            db, policy="test-login", client_host="203.0.113.11",
            limit=1, window_seconds=60, now=180,
        ) == (True, 60)
    finally:
        db.close()


def test_rate_limit_scope_isolated_by_policy_and_client():
    db = TestingSessionLocal()
    try:
        consume_rate_limit(
            db, policy="login", client_host="203.0.113.12",
            limit=1, window_seconds=60, now=120,
        )
        assert consume_rate_limit(
            db, policy="forgot-password", client_host="203.0.113.12",
            limit=1, window_seconds=60, now=120,
        )[0] is True
        assert consume_rate_limit(
            db, policy="login", client_host="203.0.113.13",
            limit=1, window_seconds=60, now=120,
        )[0] is True
        buckets = db.scalars(select(RateLimitBucket)).all()
        assert len(buckets) == 3
        assert all(len(bucket.key_hash) == 64 for bucket in buckets)
    finally:
        db.close()


def test_auth_login_rate_limit_returns_429_after_ten_attempts(client):
    payload = {"email": "unknown-rate-limit@example.com", "password": "WrongPassword123!"}
    responses = [
        client.post("/api/v1/auth/login", json=payload)
        for _ in range(11)
    ]
    assert [response.status_code for response in responses[:10]] == [401] * 10
    assert responses[10].status_code == 429
    assert int(responses[10].headers["Retry-After"]) > 0


def test_account_rate_limit_is_shared_across_source_ips():
    db = TestingSessionLocal()
    try:
        # The endpoint supplies a normalized account identifier rather than
        # the source IP, so changing networks cannot reset this quota.
        assert consume_rate_limit(
            db, policy="auth_login_account", client_host="account:user@example.com",
            limit=2, window_seconds=900, now=900,
        )[0] is True
        assert consume_rate_limit(
            db, policy="auth_login_account", client_host="account:user@example.com",
            limit=2, window_seconds=900, now=901,
        )[0] is True
        assert consume_rate_limit(
            db, policy="auth_login_account", client_host="account:user@example.com",
            limit=2, window_seconds=900, now=902,
        )[0] is False
    finally:
        db.close()


def _request(peer, forwarded=None):
    from starlette.requests import Request

    headers = []
    if forwarded is not None:
        headers.append((b"x-forwarded-for", forwarded.encode("ascii")))
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": headers,
        "client": (peer, 12345),
        "server": ("testserver", 80),
    })


def test_forwarded_ip_is_ignored_when_direct_peer_is_not_trusted(monkeypatch):
    from app.core.config import settings
    from app.services.rate_limiting import get_trusted_client_host

    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "10.0.0.0/8")
    request = _request("203.0.113.20", "198.51.100.99")
    assert get_trusted_client_host(request) == "203.0.113.20"


def test_forwarded_ip_is_used_only_through_trusted_proxy_chain(monkeypatch):
    from app.core.config import settings
    from app.services.rate_limiting import get_trusted_client_host

    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "10.0.0.0/8,192.0.2.0/24")
    request = _request("10.0.0.5", "198.51.100.8, 192.0.2.10")
    assert get_trusted_client_host(request) == "198.51.100.8"


def test_malformed_forwarded_ip_falls_back_to_direct_peer(monkeypatch):
    from app.core.config import settings
    from app.services.rate_limiting import get_trusted_client_host

    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "10.0.0.0/8")
    request = _request("10.0.0.5", "not-an-ip, 192.0.2.10")
    assert get_trusted_client_host(request) == "10.0.0.5"


def test_invalid_trusted_proxy_configuration_fails_safe(monkeypatch):
    from app.core.config import settings
    from app.services.rate_limiting import get_trusted_client_host

    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "not-a-cidr")
    request = _request("10.0.0.5", "198.51.100.8")
    assert get_trusted_client_host(request) == "10.0.0.5"


def test_settings_reject_invalid_trusted_proxy_cidr():
    import pytest
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="TRUSTED_PROXY_CIDRS"):
        Settings(
            database_url="sqlite://",
            secret_key="test-secret-key-for-settings-validation",
            trusted_proxy_cidrs="not-a-network",
        )


def test_settings_reject_invalid_admin_network_cidr():
    import pytest
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="ADMIN_ALLOWED_CIDRS"):
        Settings(
            database_url="sqlite://",
            secret_key="test-secret-key-for-settings-validation",
            admin_allowed_cidrs="invalid-network",
        )
