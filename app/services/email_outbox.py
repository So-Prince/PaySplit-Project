from sqlalchemy.orm import Session

from app.core.encryption import encrypt_auth_email_token
from app.core.security import hash_token
from app.models.payout import OutboxEvent, OutboxEventStatus


AUTH_EMAIL_EVENT = "auth.email_requested"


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
    existing = db.query(OutboxEvent).filter(
        OutboxEvent.deduplication_key == deduplication_key
    ).one_or_none()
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
