from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.encryption import encrypt_auth_email_token
from app.core.security import generate_random_token, hash_password, hash_token, verify_password
from app.models.admin import (
    AdminPasswordResetToken,
    AdminRefreshToken,
    AdminSession,
    AdminUser,
)
from app.models.payout import OutboxEvent, OutboxEventStatus
from app.schemas.admin import (
    AdminChangePasswordRequest,
    AdminForgotPasswordRequest,
    AdminMessageResponse,
    AdminProfileResponse,
    AdminResetPasswordRequest,
)
from app.services.admin_audit import record_admin_audit
from app.services.admin_security import decrypt_totp_secret, verify_totp
from app.services.rate_limiting import consume_rate_limit, rate_limit
from app.api.v1.endpoints.admin import enforce_admin_network, get_current_admin

router = APIRouter(
    prefix="/admin",
    tags=["Administrator Profile and Credential Management"],
    dependencies=[
        Depends(enforce_admin_network),
        Depends(rate_limit("admin_api", limit=120, window_seconds=60)),
    ],
)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _verify_totp_once(admin: AdminUser, code: str) -> int:
    try:
        secret = decrypt_totp_secret(admin.totp_secret_encrypted)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Administrator MFA is unavailable.",
        ) from exc
    counter = verify_totp(secret, code)
    if counter is None or (
        admin.last_totp_counter is not None and counter <= admin.last_totp_counter
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or previously used administrator MFA code.",
        )
    return counter


def _revoke_all_sessions(db: Session, admin_id: int, now: datetime) -> None:
    sessions = db.scalars(
        select(AdminSession)
        .where(AdminSession.admin_id == admin_id, AdminSession.revoked_at.is_(None))
        .with_for_update()
    ).all()
    session_ids = [row.id for row in sessions]
    for row in sessions:
        row.revoked_at = now
    if session_ids:
        refresh_tokens = db.scalars(
            select(AdminRefreshToken)
            .where(
                AdminRefreshToken.admin_session_id.in_(session_ids),
                AdminRefreshToken.revoked_at.is_(None),
            )
            .with_for_update()
        ).all()
        for token in refresh_tokens:
            token.revoked_at = now


@router.get("/profile", response_model=AdminProfileResponse)
def get_admin_profile(admin: AdminUser = Depends(get_current_admin)):
    return AdminProfileResponse(
        admin_id=admin.id,
        email=admin.email,
        role=admin.role,
        is_active=admin.is_active,
        created_at=_aware(admin.created_at).isoformat(),
        updated_at=_aware(admin.updated_at).isoformat(),
    )


@router.post("/password/change", response_model=AdminMessageResponse)
def change_admin_password(
    payload: AdminChangePasswordRequest,
    request: Request,
    admin: AdminUser = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.current_password, admin.password_hash):
        record_admin_audit(
            db, admin_id=admin.id, action="admin.password.change",
            purpose_code="credential_management", outcome="denied",
            request_id=request.headers.get("x-request-id"),
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password or MFA code is invalid.",
        )
    counter = _verify_totp_once(admin, payload.totp_code)
    now = datetime.now(timezone.utc)
    admin.password_hash = hash_password(payload.new_password)
    admin.last_totp_counter = counter
    _revoke_all_sessions(db, admin.id, now)
    tokens = db.scalars(
        select(AdminPasswordResetToken)
        .where(
            AdminPasswordResetToken.admin_id == admin.id,
            AdminPasswordResetToken.used_at.is_(None),
        )
        .with_for_update()
    ).all()
    for token in tokens:
        token.used_at = now
    record_admin_audit(
        db, admin_id=admin.id, action="admin.password.change",
        purpose_code="credential_management", outcome="success",
        request_id=request.headers.get("x-request-id"),
    )
    db.commit()
    return AdminMessageResponse(
        message="Administrator password updated. Sign in again with the new password."
    )


@router.post("/password/forgot", response_model=AdminMessageResponse)
def forgot_admin_password(
    payload: AdminForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("admin_forgot_password", limit=5, window_seconds=3600)),
):
    email = str(payload.email).strip().lower()
    allowed, retry_after = consume_rate_limit(
        db,
        policy="admin_forgot_password_account",
        client_host=f"account:{email}",
        limit=3,
        window_seconds=3600,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many administrator recovery requests. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    admin = db.scalar(
        select(AdminUser).where(
            AdminUser.email == email,
            AdminUser.is_active.is_(True),
        )
    )
    if admin is not None:
        raw_token = generate_random_token()
        token_digest = hash_token(raw_token)
        now = datetime.now(timezone.utc)
        previous_tokens = db.scalars(
            select(AdminPasswordResetToken)
            .where(
                AdminPasswordResetToken.admin_id == admin.id,
                AdminPasswordResetToken.used_at.is_(None),
            )
            .with_for_update()
        ).all()
        for previous_token in previous_tokens:
            previous_token.used_at = now
        db.add(AdminPasswordResetToken(
            admin_id=admin.id,
            token_hash=token_digest,
            expires_at=now + timedelta(minutes=settings.password_reset_expire_minutes),
        ))
        db.add(OutboxEvent(
            event_type="auth.email_requested",
            aggregate_type="admin_user",
            aggregate_id=str(admin.id),
            deduplication_key=f"admin-password-reset:{token_digest}",
            payload={
                "recipient": admin.email,
                "purpose": "admin_password_reset",
                "encrypted_token": encrypt_auth_email_token(raw_token),
            },
            status=OutboxEventStatus.PENDING,
        ))
        record_admin_audit(
            db, admin_id=admin.id, action="admin.password.recovery.requested",
            purpose_code="credential_recovery", outcome="requested",
            request_id=request.headers.get("x-request-id"),
        )
    db.commit()
    return AdminMessageResponse(
        message="If an active administrator account exists for this email, recovery instructions will be sent."
    )


@router.post("/password/reset", response_model=AdminMessageResponse)
def reset_admin_password(
    payload: AdminResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("admin_password_reset", limit=10, window_seconds=60)),
):
    now = datetime.now(timezone.utc)
    reset_token = db.scalar(
        select(AdminPasswordResetToken)
        .where(
            AdminPasswordResetToken.token_hash == hash_token(payload.token),
            AdminPasswordResetToken.used_at.is_(None),
        )
        .with_for_update()
    )
    if reset_token is None or _aware(reset_token.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired administrator recovery token.",
        )
    admin = db.scalar(
        select(AdminUser)
        .where(AdminUser.id == reset_token.admin_id)
        .with_for_update()
    )
    if admin is None or not admin.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired administrator recovery token.",
        )
    counter = _verify_totp_once(admin, payload.totp_code)
    admin.password_hash = hash_password(payload.new_password)
    admin.last_totp_counter = counter
    reset_token.used_at = now
    outstanding = db.scalars(
        select(AdminPasswordResetToken)
        .where(
            AdminPasswordResetToken.admin_id == admin.id,
            AdminPasswordResetToken.used_at.is_(None),
        )
        .with_for_update()
    ).all()
    for token in outstanding:
        token.used_at = now
    _revoke_all_sessions(db, admin.id, now)
    record_admin_audit(
        db, admin_id=admin.id, action="admin.password.recovery.completed",
        purpose_code="credential_recovery", outcome="success",
        request_id=request.headers.get("x-request-id"),
    )
    db.commit()
    return AdminMessageResponse(
        message="Administrator password reset successfully. Sign in again."
    )
