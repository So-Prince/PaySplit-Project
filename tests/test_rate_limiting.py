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
