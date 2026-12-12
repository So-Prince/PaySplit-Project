from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.notification import Notification
from app.models.notification_preferences import NotificationPreference
from app.services.email_outbox import queue_notification_email


OPTIONAL_EMAIL_PREFERENCES = {
    "salary_received": "salary_received_email_enabled",
    "beneficiary_payout_successful": "successful_disbursement_email_enabled",
    "monthly_split_summary": "monthly_split_summary_email_enabled",
}

MANDATORY_EMAIL_TYPES = {
    "verification_result",
    "beneficiary_payout_failed",
    "beneficiary_payout_reversed",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _queue_email_for_notification(
    db: Session,
    *,
    user_id: int,
    notification_type: str,
    deduplication_key: str,
    data: dict | None,
) -> None:
    preference_field = OPTIONAL_EMAIL_PREFERENCES.get(notification_type)
    if preference_field is None and notification_type not in MANDATORY_EMAIL_TYPES:
        return

    if preference_field is not None:
        preferences = db.scalar(
            select(NotificationPreference).where(
                NotificationPreference.user_id == user_id
            )
        )
        if preferences is not None and not getattr(preferences, preference_field):
            return

    queue_notification_email(
        db,
        user_id=user_id,
        notification_key=deduplication_key,
        template=notification_type,
        data=data or {},
    )


def create_notification(
    db: Session,
    *,
    user_id: int,
    notification_type: str,
    title: str,
    body: str,
    deduplication_key: str,
    data: dict | None = None,
) -> Notification:
    """Create an idempotent in-app notice and eligible email in one transaction."""
    existing = db.scalar(
        select(Notification).where(
            Notification.user_id == user_id,
            Notification.deduplication_key == deduplication_key,
        )
    )
    if existing is not None:
        return existing

    notification = Notification(
        user_id=user_id,
        notification_type=notification_type,
        title=title,
        body=body,
        data=data,
        deduplication_key=deduplication_key,
    )
    db.add(notification)
    db.flush()
    _queue_email_for_notification(
        db,
        user_id=user_id,
        notification_type=notification_type,
        deduplication_key=deduplication_key,
        data=data,
    )
    return notification


def unread_notification_count(db: Session, user_id: int) -> int:
    return int(
        db.scalar(
            select(func.count(Notification.id)).where(
                Notification.user_id == user_id,
                Notification.read_at.is_(None),
            )
        ) or 0
    )


def mark_notification_read(
    db: Session,
    *,
    notification_id: int,
    user_id: int,
) -> Notification | None:
    notification = db.scalar(
        select(Notification)
        .where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
        )
        .with_for_update()
    )
    if notification is None:
        return None

    if notification.read_at is None:
        notification.read_at = utc_now()
        db.flush()
    return notification


def mark_all_notifications_read(db: Session, user_id: int) -> int:
    result = db.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=utc_now())
    )
    return int(result.rowcount or 0)
