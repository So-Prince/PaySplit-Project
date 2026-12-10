from datetime import date

from app.models.product_event import ProductEvent
from app.services.product_analytics import record_support_contact_event
from tests.conftest import TestingSessionLocal, get_auth_email_token


def test_signup_and_email_verification_events_are_recorded(client):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "Metric",
            "last_name": "Tester",
            "email": "metric.tester@example.com",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
        },
    )
    assert response.status_code == 201

    token = get_auth_email_token(
        "metric.tester@example.com",
        "email_verification",
    )
    verify_response = client.post(
        "/api/v1/auth/verify-email",
        json={"token": token},
    )
    assert verify_response.status_code == 200

    db = TestingSessionLocal()
    try:
        names = {
            row.event_name
            for row in db.query(ProductEvent).all()
        }
        assert "signup_attempt" in names
        assert "signup_completed" in names
        assert "email_verified" in names
    finally:
        db.close()


def test_support_contact_event_is_pii_minimised(client):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "Support",
            "last_name": "Tester",
            "email": "support.tester@example.com",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
        },
    )
    assert response.status_code == 201

    db = TestingSessionLocal()
    try:
        user = db.query(__import__("app.models.user", fromlist=["User"]).User).filter_by(
            email="support.tester@example.com"
        ).one()
        event_row = record_support_contact_event(
            db,
            user_id=user.id,
            category="onboarding",
            source="in_app",
        )
        db.commit()
        assert event_row.event_name == "support_contact_received"
        assert event_row.properties == {"category": "onboarding", "source": "in_app"}
    finally:
        db.close()
