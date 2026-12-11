from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user

from app.models.user import User

from app.models.verification import (
    IdentityType,
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)

from app.providers.ninja_identity import (
    NinjaIdentityProvider,
    NinjaProviderError,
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


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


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
    Submit a BVN/NIN for server-side Ninja verify-mode matching.

    The submitted identity number is used only in the outbound provider
    request. It is never persisted, returned, or written to application logs.
    """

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

    if not locked_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email before starting identity verification.",
        )

    profile_fields = [
        locked_user.first_name,
        locked_user.last_name,
        locked_user.country_code,
        locked_user.phone_number,
    ]
    if locked_user.profile_completed_at is None or any(
        not value for value in profile_fields
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please complete your profile before starting identity verification.",
        )

    if (locked_user.country_code or "").upper() != "NG":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Identity verification is not yet available for your country.",
        )

    # Fail closed if the provider is not configured. Do not create a
    # misleading in-progress record that cannot be submitted.
    if settings.ninja_api_key is None or not settings.ninja_api_key.get_secret_value():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Identity verification is temporarily unavailable.",
        )

    latest_record = db.scalar(
        select(VerificationRecord)
        .where(VerificationRecord.user_id == locked_user.id)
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

    identity_type = IdentityType(request.identity_type.value)
    verification = VerificationRecord(
        user_id=locked_user.id,
        country_code="NG",
        identity_type=identity_type,
        status=VerificationStatus.IN_PROGRESS,
        provider_name="ninja",
        provider_reference=None,
        provider_status="submitted",
        identity_reference=None,
        liveness_required=settings.kyc_liveness_required,
        liveness_status=(
            LivenessStatus.NOT_STARTED
            if settings.kyc_liveness_required
            else LivenessStatus.NOT_REQUIRED
        ),
        submitted_at=utc_now(),
    )
    db.add(verification)
    db.commit()
    db.refresh(verification)

    provider = NinjaIdentityProvider(
        secret_key=settings.ninja_api_key.get_secret_value(),
        base_url=settings.ninja_base_url,
    )
    reference = f"paysplit-kyc-{locked_user.id}-{verification.id}"

    try:
        recommendation, provider_reference = provider.verify(
            identity_type=request.identity_type.value,
            identity_number=request.id_number,
            first_name=locked_user.first_name or "",
            last_name=locked_user.last_name or "",
            reference=reference,
        )
    except NinjaProviderError:
        # A timeout or provider error is an unknown outcome, not a rejection.
        # Keep the record active for controlled manual reconciliation.
        verification.status = VerificationStatus.PENDING_REVIEW
        verification.provider_status = "outcome_unknown"
        verification.failure_reason_code = "provider_unavailable"
        db.commit()
        db.refresh(verification)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The identity provider could not confirm the result. "
                "Your request is under review; do not submit it again."
            ),
        )

    verification.provider_reference = (
        provider_reference[:255] if provider_reference else reference
    )
    verification.provider_status = recommendation
    verification.decision_at = utc_now()

    if recommendation == "accept":
        verification.status = (
            VerificationStatus.ACTION_REQUIRED
            if verification.liveness_required
            else VerificationStatus.APPROVED
        )
        verification.failure_reason_code = None
    elif recommendation == "review":
        verification.status = VerificationStatus.PENDING_REVIEW
        verification.failure_reason_code = None
    else:
        verification.status = VerificationStatus.REJECTED
        verification.failure_reason_code = recommendation

    db.commit()
    db.refresh(verification)

    message = {
        "accept": (
            "Your identity was verified. Complete the required liveness check "
            "before using restricted financial features."
            if verification.liveness_required
            else "Your identity was successfully verified."
        ),
        "review": "Your identity verification requires additional review.",
        "reject": "Your identity details could not be verified.",
        "not_found": "No matching identity record was found.",
    }[recommendation]

    return VerificationStatusResponse(
        verification=verification,
        message=message,
    )


@router.get(
    "/me",
    response_model=VerificationStatusResponse,
)
def get_my_verification_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Retrieve only the authenticated user's latest verification record."""

    verification = db.scalar(
        select(VerificationRecord)
        .where(VerificationRecord.user_id == current_user.id)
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
