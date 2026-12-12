from uuid import uuid4

from sqlalchemy import select

from app.models.notification import Notification
from app.models.payout import OutboxEvent
from app.services.email_outbox import NOTIFICATION_EMAIL_EVENT
from app.models.user import User
from app.services.notifications import create_notification
from tests.conftest import TestingSessionLocal
from tests.test_wallets import create_verified_user


def _seed_notification(email, client, caplog):
    headers = create_verified_user(client, caplog, email)
    db = TestingSessionLocal()
    user = db.scalar(select(User).where(User.email == email))
    notification = create_notification(
        db,
        user_id=user.id,
        notification_type="salary_received",
        title="Salary payment received",
        body="NGN 250,000.00 was credited to your PaySplit Salary Account.",
        deduplication_key=f"test-salary-{uuid4().hex}",
        data={"amount_minor": 25_000_000, "currency_code": "NGN"},
    )
    db.commit()
    notification_id = notification.id
    db.close()
    return headers, notification_id


def test_notification_inbox_and_unread_count(client, caplog):
    headers, notification_id = _seed_notification(
        "notification-inbox@example.com", client, caplog
    )

    response = client.get("/api/v1/notifications", headers=headers)
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == notification_id
    assert response.json()[0]["notification_type"] == "salary_received"
    assert response.json()[0]["data"]["amount_minor"] == 25_000_000

    count = client.get(
        "/api/v1/notifications/unread-count",
        headers=headers,
    )
    assert count.status_code == 200
    assert count.json() == {"unread_count": 1}

    unread = client.get(
        "/api/v1/notifications",
        headers=headers,
        params={"unread_only": True},
    )
    assert len(unread.json()) == 1


def test_user_can_mark_notification_read(client, caplog):
    headers, notification_id = _seed_notification(
        "notification-read@example.com", client, caplog
    )

    response = client.patch(
        f"/api/v1/notifications/{notification_id}/read",
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["read_at"] is not None

    count = client.get(
        "/api/v1/notifications/unread-count",
        headers=headers,
    )
    assert count.json() == {"unread_count": 0}

    # Marking an already-read notification is idempotent.
    again = client.patch(
        f"/api/v1/notifications/{notification_id}/read",
        headers=headers,
    )
    assert again.status_code == 200
    assert again.json()["read_at"] == response.json()["read_at"]


def test_user_can_mark_all_notifications_read(client, caplog):
    headers = create_verified_user(
        client, caplog, "notification-read-all@example.com"
    )
    db = TestingSessionLocal()
    user = db.scalar(
        select(User).where(User.email == "notification-read-all@example.com")
    )
    for index in range(3):
        create_notification(
            db,
            user_id=user.id,
            notification_type="split_execution_completed",
            title=f"Split {index}",
            body="Salary split completed.",
            deduplication_key=f"split-test-{index}-{uuid4().hex}",
        )
    db.commit()
    db.close()

    response = client.post(
        "/api/v1/notifications/read-all",
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json() == {"updated_count": 3}

    count = client.get(
        "/api/v1/notifications/unread-count",
        headers=headers,
    )
    assert count.json() == {"unread_count": 0}


def test_user_cannot_read_another_users_notification(client, caplog):
    owner_headers, notification_id = _seed_notification(
        "notification-owner@example.com", client, caplog
    )
    other_headers = create_verified_user(
        client, caplog, "notification-other@example.com"
    )

    response = client.patch(
        f"/api/v1/notifications/{notification_id}/read",
        headers=other_headers,
    )
    assert response.status_code == 404

    inbox = client.get(
        "/api/v1/notifications",
        headers=other_headers,
    )
    assert inbox.status_code == 200
    assert inbox.json() == []


def test_notification_endpoints_require_authentication(client):
    assert client.get("/api/v1/notifications").status_code == 401
    assert client.get("/api/v1/notifications/unread-count").status_code == 401



def test_notification_creation_is_idempotent_for_same_user_and_key(client, caplog):
    email = "notification-idempotency@example.com"
    create_verified_user(client, caplog, email)
    db = TestingSessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == email))
        values = {
            "user_id": user.id,
            "notification_type": "salary_received",
            "title": "Salary received",
            "body": "Your salary was credited.",
            "deduplication_key": "salary-receipt:provider-ref-001",
            "data": {"currency_code": "NGN", "amount_minor": 25000000},
        }
        first = create_notification(db, **values)
        db.commit()
        replay = create_notification(db, **values)
        db.commit()

        assert replay.id == first.id
        assert db.query(Notification).filter(
            Notification.user_id == user.id,
            Notification.deduplication_key == values["deduplication_key"],
        ).count() == 1
    finally:
        db.close()



def test_optional_salary_email_preference_suppresses_only_email(client, caplog):
    email = "notification-preference-off@example.com"
    headers = create_verified_user(client, caplog, email)
    updated = client.put(
        "/api/v1/notifications/preferences",
        headers=headers,
        json={"salary_received_email_enabled": False},
    )
    assert updated.status_code == 200
    assert updated.json()["salary_received_email_enabled"] is False

    db = TestingSessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == email))
        notification = create_notification(
            db,
            user_id=user.id,
            notification_type="salary_received",
            title="Salary received",
            body="Your salary was credited.",
            deduplication_key="preference-off-salary-event",
            data={"currency_code": "NGN", "amount_minor": 100000},
        )
        db.commit()
        assert notification.id is not None
        assert db.query(Notification).filter_by(
            user_id=user.id,
            deduplication_key="preference-off-salary-event",
        ).count() == 1
        assert db.query(OutboxEvent).filter(
            OutboxEvent.event_type == NOTIFICATION_EMAIL_EVENT,
            OutboxEvent.payload["template"].as_string() == "salary_received",
        ).count() == 0
    finally:
        db.close()


def test_mandatory_service_email_ignores_optional_email_preferences(client, caplog):
    email = "notification-mandatory-email@example.com"
    headers = create_verified_user(client, caplog, email)
    updated = client.put(
        "/api/v1/notifications/preferences",
        headers=headers,
        json={
            "salary_received_email_enabled": False,
            "successful_disbursement_email_enabled": False,
            "monthly_split_summary_email_enabled": False,
        },
    )
    assert updated.status_code == 200

    db = TestingSessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == email))
        create_notification(
            db,
            user_id=user.id,
            notification_type="verification_result",
            title="Identity verification approved",
            body="Your identity verification was approved.",
            deduplication_key="mandatory-verification-result",
            data={"status": "approved"},
        )
        db.commit()
        event = db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_type == NOTIFICATION_EMAIL_EVENT,
            OutboxEvent.payload["template"].as_string() == "verification_result",
        ))
        assert event is not None
        assert event.event_type == NOTIFICATION_EMAIL_EVENT
        assert event.payload["template"] == "verification_result"
    finally:
        db.close()


def test_notification_preferences_are_user_scoped_and_authenticated(client, caplog):
    headers_a = create_verified_user(client, caplog, "notification-pref-a@example.com")
    headers_b = create_verified_user(client, caplog, "notification-pref-b@example.com")
    response = client.put(
        "/api/v1/notifications/preferences",
        headers=headers_a,
        json={"monthly_split_summary_email_enabled": False},
    )
    assert response.status_code == 200
    assert response.json()["monthly_split_summary_email_enabled"] is False
    other = client.get("/api/v1/notifications/preferences", headers=headers_b)
    assert other.status_code == 200
    assert other.json()["monthly_split_summary_email_enabled"] is True
    assert client.get("/api/v1/notifications/preferences").status_code == 401
    assert client.put("/api/v1/notifications/preferences", headers=headers_a, json={}).status_code == 422


def test_same_monthly_email_key_is_unique_per_customer(client, caplog):
    email_a = "monthly-notification-a@example.com"
    email_b = "monthly-notification-b@example.com"
    create_verified_user(client, caplog, email_a)
    create_verified_user(client, caplog, email_b)
    db = TestingSessionLocal()
    try:
        user_a = db.scalar(select(User).where(User.email == email_a))
        user_b = db.scalar(select(User).where(User.email == email_b))
        for user in (user_a, user_b):
            create_notification(
                db,
                user_id=user.id,
                notification_type="monthly_split_summary",
                title="Monthly summary",
                body="Your monthly summary is ready.",
                deduplication_key="monthly_split_summary:2026-11:NGN",
                data={
                    "period_label": "November 2026",
                    "currency_code": "NGN",
                    "salary_received_minor": 100000,
                    "salary_payment_count": 1,
                    "allocated_minor": 50000,
                    "successful_disbursements_minor": 0,
                    "split_count": 1,
                },
            )
        db.commit()
        events = db.scalars(select(OutboxEvent).where(
            OutboxEvent.event_type == NOTIFICATION_EMAIL_EVENT,
            OutboxEvent.payload["template"].as_string() == "monthly_split_summary",
        )).all()
        assert len(events) == 2
        assert len({event.deduplication_key for event in events}) == 2
    finally:
        db.close()
