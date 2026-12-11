from datetime import datetime, timedelta, timezone

import jwt

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.security import (
    create_access_token,
    generate_random_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.auth import AuthToken, RefreshSession
from app.models.user import User
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshTokenRequest,
    RegisterRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserResponse,
    VerifyEmailRequest,
)
from app.services.email_outbox import queue_auth_email
from app.services.product_analytics import record_product_event
from app.services.rate_limiting import consume_rate_limit, rate_limit

router = APIRouter(prefix="/auth", tags=["Authentication"])


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def create_one_time_token(
    db: Session,
    user: User,
    purpose: str,
    expires_minutes: int,
) -> str:
    raw_token = generate_random_token()
    token_record = AuthToken(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        purpose=purpose,
        expires_at=utc_now() + timedelta(minutes=expires_minutes),
    )
    db.add(token_record)
    return raw_token


def create_refresh_session(db: Session, user: User) -> str:
    raw_token = generate_random_token()
    session = RefreshSession(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        expires_at=utc_now() + timedelta(
            days=settings.refresh_token_expire_days
        ),
    )
    db.add(session)
    return raw_token


def create_token_response(db: Session, user: User) -> TokenResponse:
    refresh_token = create_refresh_session(db, user)
    access_token = create_access_token(user.id)
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserResponse.model_validate(user),
    )


@router.post(
    "/register",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    request: RegisterRequest,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("auth_register", limit=5, window_seconds=3600)),
):
    email = str(request.email).strip().lower()
    record_product_event(
        db,
        event_name="signup_attempt",
        entity_type="signup_attempt",
    )
    db.commit()

    existing_user = db.scalar(select(User).where(User.email == email))
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        first_name=request.first_name,
        last_name=request.last_name,
        email=email,
        password_hash=hash_password(request.password),
        is_email_verified=False,
        is_active=True,
    )

    db.add(user)

    try:
        db.flush()

        token = create_one_time_token(
            db=db,
            user=user,
            purpose="email_verification",
            expires_minutes=settings.email_verification_expire_minutes,
        )

        queue_auth_email(
            db,
            user_id=user.id,
            email=user.email,
            purpose="email_verification",
            token=token,
        )

        db.commit()

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )
    except Exception:
        db.rollback()
        raise

    return MessageResponse(
        message=(
            "Registration successful. "
            "Check your email for the verification instructions."
        )
    )


@router.post("/verify-email", response_model=MessageResponse)
def verify_email(
    request: VerifyEmailRequest,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("auth_verify_email", limit=10, window_seconds=60)),
):
    token_record = db.scalar(
        select(AuthToken)
        .where(
            AuthToken.token_hash == hash_token(request.token),
            AuthToken.purpose == "email_verification",
            AuthToken.used_at.is_(None),
        )
        .with_for_update()
    )

    if token_record is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token.",
        )

    if ensure_aware(token_record.expires_at) <= utc_now():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token.",
        )

    user = db.get(User, token_record.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unable to verify this account.",
        )

    token_record.used_at = utc_now()
    user.is_email_verified = True
    db.commit()

    return MessageResponse(message="Email address verified successfully.")


@router.post("/login", response_model=TokenResponse)
def login(
    request: LoginRequest,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("auth_login", limit=10, window_seconds=60)),
):
    email = str(request.email).strip().lower()
    account_allowed, account_retry_after = consume_rate_limit(
        db,
        policy="auth_login_account",
        client_host=f"account:{email}",
        limit=10,
        window_seconds=900,
    )
    if not account_allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many sign-in attempts for this account. Try again later.",
            headers={"Retry-After": str(account_retry_after)},
        )
    user = db.scalar(select(User).where(User.email == email))

    if user is None or not verify_password(request.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is unavailable.",
        )

    if not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email before logging in.",
        )

    response = create_token_response(db, user)
    record_product_event(
        db,
        event_name="user_login",
        user_id=user.id,
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()
    return response


@router.post("/refresh", response_model=TokenResponse)
def refresh_tokens(
    request: RefreshTokenRequest,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("auth_refresh", limit=30, window_seconds=60)),
):
    token_digest = hash_token(request.refresh_token)
    session = db.scalar(
        select(RefreshSession)
        .where(RefreshSession.token_hash == token_digest)
        .with_for_update()
    )

    if session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
        )

    if session.revoked_at is not None:

        # A revoked token with a replacement pointer was previously
        # rotated. Its reuse may indicate token theft or replay.
        if session.replaced_by_session_id is not None:

            active_sessions = db.scalars(
                select(RefreshSession)
                .where(
                    RefreshSession.user_id == session.user_id,
                    RefreshSession.revoked_at.is_(None),
                )
                .with_for_update()
            ).all()

            for active_session in active_sessions:
                active_session.revoked_at = utc_now()

            db.commit()

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked.",
        )

    if ensure_aware(session.expires_at) <= utc_now():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired.",
        )

    user = db.get(User, session.user_id)
    if user is None or not user.is_active or not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is unavailable.",
        )

    session.revoked_at = utc_now()
    response = create_token_response(db, user)
    db.flush()

    replacement = db.scalar(
        select(RefreshSession).where(
            RefreshSession.token_hash == hash_token(response.refresh_token)
        )
    )
    if replacement is not None:
        session.replaced_by_session_id = replacement.id

    db.commit()
    return response


@router.post("/logout", response_model=MessageResponse)
def logout(request: LogoutRequest, db: Session = Depends(get_db)):
    session = db.scalar(
        select(RefreshSession)
        .where(RefreshSession.token_hash == hash_token(request.refresh_token))
        .with_for_update()
    )

    if session is not None and session.revoked_at is None:
        session.revoked_at = utc_now()
        db.commit()

    return MessageResponse(message="Logout successful.")


@router.post("/forgot-password", response_model=MessageResponse)
def forgot_password(
    request: ForgotPasswordRequest,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("auth_forgot_password", limit=5, window_seconds=3600)),
):
    email = str(request.email).strip().lower()
    user = db.scalar(
        select(User).where(
            User.email == email,
            User.is_active.is_(True),
        )
    )

    if user is not None:
        token = create_one_time_token(
            db=db,
            user=user,
            purpose="password_reset",
            expires_minutes=settings.password_reset_expire_minutes,
        )
        queue_auth_email(
            db,
            user_id=user.id,
            email=user.email,
            purpose="password_reset",
            token=token,
        )
        db.commit()

    return MessageResponse(
        message=(
            "If an eligible account exists for this email, "
            "password-reset instructions will be sent."
        )
    )


@router.post("/reset-password", response_model=MessageResponse)
def reset_password(
    request: ResetPasswordRequest,
    db: Session = Depends(get_db),
    _rate_limit: None = Depends(rate_limit("auth_reset_password", limit=10, window_seconds=60)),
):
    token_record = db.scalar(
        select(AuthToken)
        .where(
            AuthToken.token_hash == hash_token(request.token),
            AuthToken.purpose == "password_reset",
            AuthToken.used_at.is_(None),
        )
        .with_for_update()
    )

    if token_record is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password-reset token.",
        )

    if ensure_aware(token_record.expires_at) <= utc_now():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password-reset token.",
        )

    user = db.get(User, token_record.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unable to reset this account's password.",
        )

    token_record.used_at = utc_now()
    user.password_hash = hash_password(request.new_password)

    sessions = db.scalars(
        select(RefreshSession)
        .where(
            RefreshSession.user_id == user.id,
            RefreshSession.revoked_at.is_(None),
        )
        .with_for_update()
    ).all()

    for session in sessions:
        session.revoked_at = utc_now()

    db.commit()
    return MessageResponse(message="Password has been reset successfully.")


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user
