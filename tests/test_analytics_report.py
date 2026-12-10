from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from app.analytics.report import build_report
from app.models.product_event import ProductEvent
from app.models.user import User
from tests.conftest import TestingSessionLocal


def _user(db, *, created_at):
    user = User(
        email=f"{uuid4().hex}@example.com",
        password_hash="test-hash",
        first_name="Metrics",
        last_name="Tester",
        country_code="NG",
        is_email_verified=True,
        created_at=created_at,
    )
    db.add(user)
    db.flush()
    return user


def _event(
    db,
    *,
    name,
    occurred_at,
    user_id=None,
    properties=None,
):
    db.add(
        ProductEvent(
            event_key=uuid4().hex,
            event_name=name,
            user_id=user_id,
            entity_type="test",
            entity_id=None,
            properties=properties,
            occurred_at=occurred_at,
        )
    )


def test_report_uses_half_open_utc_period_and_reports_zero_denominators():
    db = TestingSessionLocal()
    try:
        user = _user(
            db,
            created_at=datetime(2026, 12, 10, 12, tzinfo=timezone.utc),
        )
        _event(
            db,
            name="signup_attempt",
            occurred_at=datetime(2026, 12, 10, 11, tzinfo=timezone.utc),
        )
        _event(
            db,
            name="signup_completed",
            occurred_at=datetime(2026, 12, 10, 12, tzinfo=timezone.utc),
            user_id=user.id,
        )
        _event(
            db,
            name="user_login",
            occurred_at=datetime(2027, 1, 1, 0, tzinfo=timezone.utc),
            user_id=user.id,
        )
        db.commit()

        report = build_report(
            db,
            date(2026, 12, 1),
            date(2026, 12, 31),
            retention_day=30,
        )
        metrics = report["metrics"]

        assert metrics["signup_completion_rate"] == {
            "numerator": 1,
            "denominator": 1,
            "rate": 1.0,
        }
        assert metrics["email_verification_rate"]["denominator"] == 1
        assert metrics["email_verification_rate"]["numerator"] == 0
        assert metrics["active_user_retention"]["denominator"] == 0
        assert metrics["active_user_retention"]["rate"] is None
        assert report["period"]["timezone"] == "UTC"
    finally:
        db.close()


def test_report_calculates_d_day_retention_from_login_events():
    db = TestingSessionLocal()
    try:
        signup_at = datetime(2026, 11, 1, 10, tzinfo=timezone.utc)
        user = _user(db, created_at=signup_at)
        _event(
            db,
            name="signup_completed",
            occurred_at=signup_at,
            user_id=user.id,
        )
        _event(
            db,
            name="user_login",
            occurred_at=signup_at + timedelta(days=7, hours=2),
            user_id=user.id,
        )
        db.commit()

        report = build_report(
            db,
            date(2026, 11, 1),
            date(2026, 11, 30),
            retention_day=7,
        )
        retention = report["metrics"]["active_user_retention"]
        assert retention["numerator"] == 1
        assert retention["denominator"] == 1
        assert retention["rate"] == 1.0
    finally:
        db.close()


def test_report_excludes_events_at_end_date_exclusive_boundary():
    db = TestingSessionLocal()
    try:
        # Use a dedicated future cohort window to avoid collisions with
        # other tests sharing the in-memory SQLite database.
        user = _user(
            db,
            created_at=datetime(2099, 1, 10, 12, tzinfo=timezone.utc),
        )
        _event(
            db,
            name="signup_attempt",
            occurred_at=datetime(2099, 2, 1, 0, tzinfo=timezone.utc),
        )
        _event(
            db,
            name="signup_completed",
            occurred_at=datetime(2099, 2, 1, 0, tzinfo=timezone.utc),
            user_id=user.id,
        )
        db.commit()

        report = build_report(
            db,
            date(2099, 1, 1),
            date(2099, 1, 31),
            retention_day=30,
        )
        assert report["metrics"]["signup_completion_rate"]["numerator"] == 0
        assert report["metrics"]["signup_completion_rate"]["denominator"] == 0
    finally:
        db.close()
