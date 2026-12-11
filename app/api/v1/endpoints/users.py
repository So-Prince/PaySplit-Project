from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.schemas.profile import (
    ProfileResponse,
    ProfileStatusResponse,
    ProfileUpdateRequest,
)
from app.services.phone import (
    PhoneNumberValidationError,
    normalize_phone_number,
)

router = APIRouter(prefix="/users", tags=["User Profile"])


def get_missing_profile_fields(user: User) -> list[str]:
    missing = []

    if not user.first_name:
        missing.append("first_name")

    if not user.last_name:
        missing.append("last_name")

    if not user.country_code:
        missing.append("country_code")

    if not user.phone_number:
        missing.append("phone_number")

    return missing


@router.get("/me/profile", response_model=ProfileResponse)
def get_my_profile(
    current_user: User = Depends(get_current_user),
):
    """Return the authenticated user's profile."""
    return current_user


@router.put("/me/profile", response_model=ProfileResponse)
def update_my_profile(
    request: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Update the authenticated user's profile.

    Email verification is required before profile setup.
    Phone numbers are validated and stored in E.164 format.
    """

    if not current_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email before completing your profile.",
        )

    try:
        normalized_phone = normalize_phone_number(
            request.phone_number,
            request.country_code,
        )

    except PhoneNumberValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    if request.first_name is not None:
        current_user.first_name = request.first_name

    if request.last_name is not None:
        current_user.last_name = request.last_name

    current_user.country_code = request.country_code
    current_user.phone_number = normalized_phone

    missing_fields = get_missing_profile_fields(current_user)

    if missing_fields:
        current_user.profile_completed_at = None

    elif current_user.profile_completed_at is None:
        current_user.profile_completed_at = datetime.now(timezone.utc)

    db.add(current_user)
    db.commit()
    db.refresh(current_user)

    return current_user


@router.get(
    "/me/profile/status",
    response_model=ProfileStatusResponse,
)
def get_my_profile_status(
    current_user: User = Depends(get_current_user),
):
    """Return the authenticated user's profile completion status."""

    missing_fields = get_missing_profile_fields(current_user)

    return ProfileStatusResponse(
        profile_completed=len(missing_fields) == 0,
        profile_completed_at=current_user.profile_completed_at,
        missing_fields=missing_fields,
    )