from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user

from app.models.user import User

from app.models.verification import (
    IdentityType,
    VerificationRecord,
    VerificationStatus,
)

from app.schemas.verification import (
    NigerianIdentityType,
    VerificationStartRequest,
    VerificationStatusResponse,
)


router = APIRouter(
    prefix="/verification",
    tags=["Identity Verification"],
)


ACTIVE_STATUSES = {
    VerificationStatus.NOT_STARTED,
    VerificationStatus.IN_PROGRESS,
    VerificationStatus.PENDING_REVIEW,
    VerificationStatus.ACTION_REQUIRED,
}


@router.post(
    "/me",
    response_model=VerificationStatusResponse,
    status_code=status.HTTP_201_CREATED,
)
def start_identity_verification(
    request: VerificationStartRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Start the identity-verification workflow.

    This endpoint currently records the user's selected identity type.
    Actual identity submission requires an approved provider integration.
    """

    # Lock the user row to reduce the risk of concurrent
    # requests creating duplicate active verification records.
    locked_user = db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
    )

    if locked_user is None or not locked_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    # Email verification is mandatory.
    if not locked_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email before starting identity verification.",
        )

    # Profile completion is mandatory.
    profile_fields = [
        locked_user.first_name,
        locked_user.last_name,
        locked_user.country_code,
        locked_user.phone_number,
    ]

    if (
        locked_user.profile_completed_at is None
        or any(not value for value in profile_fields)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please complete your profile before starting identity verification.",
        )

    # The first KYC implementation supports Nigeria only.
    if locked_user.country_code.upper() != "NG":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Identity verification is not yet available for your country.",
        )

    # Retrieve the most recent verification record.
    latest_record = db.scalar(
        select(VerificationRecord)
        .where(
            VerificationRecord.user_id == locked_user.id
        )
        .order_by(
            VerificationRecord.created_at.desc(),
            VerificationRecord.id.desc(),
        )
        .limit(1)
    )

    if latest_record is not None:

        if latest_record.status in ACTIVE_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An identity-verification workflow already exists.",
            )

        if latest_record.status == VerificationStatus.APPROVED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Your identity verification has already been approved.",
            )

    # Map the API-supported identity selection to the database enum.
    identity_type = IdentityType(request.identity_type.value)

    verification = VerificationRecord(
        user_id=locked_user.id,
        country_code=locked_user.country_code.upper(),
        identity_type=identity_type,
        status=VerificationStatus.NOT_STARTED,
        provider_name=None,
        provider_reference=None,
        provider_status=None,
        identity_reference=None,
    )

    db.add(verification)
    db.commit()
    db.refresh(verification)

    return VerificationStatusResponse(
        verification=verification,
        message=(
            "Your identity-verification option has been saved. "
            "Submission to a verification provider is not yet available."
        ),
    )


@router.get(
    "/me",
    response_model=VerificationStatusResponse,
)
def get_my_verification_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Retrieve the authenticated user's latest verification record.

    Users cannot retrieve another user's verification information.
    """

    verification = db.scalar(
        select(VerificationRecord)
        .where(
            VerificationRecord.user_id == current_user.id
        )
        .order_by(
            VerificationRecord.created_at.desc(),
            VerificationRecord.id.desc(),
        )
        .limit(1)
    )

    if verification is None:
        return VerificationStatusResponse(
            verification=None,
            message="You have not started identity verification.",
        )

    return VerificationStatusResponse(
        verification=verification,
        message="Identity-verification status retrieved successfully.",
    )