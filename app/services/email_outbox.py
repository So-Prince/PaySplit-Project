import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.encryption import encrypt_auth_email_token
from app.core.security import hash_token
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.models.user import User


AUTH_EMAIL_EVENT = "auth.email_requested"
NOTIFICATION_EMAIL_EVENT = "notification.email_requested"


def queue_auth_email(
    db: Session,
    *,
    user_id: int,
    email: str,
    purpose: str,
    token: str,
) -> OutboxEvent:
    """Queue an encrypted, deduplicated auth email in the caller's transaction."""
    if purpose not in {"email_verification", "password_reset"}:
        raise ValueError("Unsupported authentication email purpose.")
    token_digest = hash_token(token)
    deduplication_key = f"auth-email:{purpose}:{token_digest}"
    existing = db.scalar(
        select(OutboxEvent).where(OutboxEvent.deduplication_key == deduplication_key)
    )
    if existing is not None:
        return existing

    event = OutboxEvent(
        event_type=AUTH_EMAIL_EVENT,
        aggregate_type="user",
        aggregate_id=str(user_id),
        deduplication_key=deduplication_key,
        payload={
            "recipient": email,
            "purpose": purpose,
            "encrypted_token": encrypt_auth_email_token(token),
        },
        status=OutboxEventStatus.PENDING,
    )
    db.add(event)
    db.flush()
    return event


def queue_notification_email(
    db: Session,
    *,
    user_id: int,
    notification_key: str,
    template: str,
    data: dict,
) -> OutboxEvent | None:
    """Queue a non-secret transactional email in the caller's transaction."""
    user = db.get(User, user_id)
    if user is None or not user.is_active or not user.is_email_verified or not user.email:
        return None

    deduplication_digest = hashlib.sha256(
        f"{user_id}:{notification_key}".encode("utf-8")
    ).hexdigest()
    deduplication_key = f"notification-email:{deduplication_digest}"
    existing = db.scalar(
        select(OutboxEvent).where(OutboxEvent.deduplication_key == deduplication_key)
    )
    if existing is not None:
        return existing

    event = OutboxEvent(
        event_type=NOTIFICATION_EMAIL_EVENT,
        aggregate_type="notification",
        aggregate_id=f"user:{user_id}",
        deduplication_key=deduplication_key,
        payload={
            "recipient": user.email,
            "template": template,
            "data": data or {},
        },
        status=OutboxEventStatus.PENDING,
    )
    db.add(event)
    db.flush()
    return event
