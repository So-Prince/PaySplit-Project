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
from app.providers.ninja_identity import NinjaIdentityProvider, NinjaProviderError
from app.schemas.verification import (
    HostedVerificationLinkResponse,
    NigerianIdentityType,
    VerificationRecordResponse,
)
from app.services.rate_limiting import consume_rate_limit, rate_limit

router = APIRouter(prefix="/verification", tags=["Identity Verification"])


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@router.post(
    "/hosted-link",
    response_model=HostedVerificationLinkResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_hosted_kyc_link(
    identity_type: NigerianIdentityType,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    _ip_limit: None = Depends(
        rate_limit("ninja_hosted_kyc_ip", limit=10, window_seconds=3600)
    ),
):
    """Create a one-time Ninja-hosted BVN/NIN + selfie/liveness journey.

    The configured flow for the selected identity type must have selfie_required
    and liveness_required enabled in Ninja's dashboard. PaySplit only trusts the
    signed completion webhook, never a browser redirect.
    """
    if not current_user.is_active or not current_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An active, email-verified account is required.",
        )
    if (
        current_user.profile_completed_at is None
        or not current_user.first_name
        or not current_user.last_name
        or not current_user.country_code
        or not current_user.phone_number
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Complete your profile before starting identity verification.",
        )
    if current_user.country_code.upper() != "NG":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nigerian identity verification is available only for Nigerian profiles.",
        )

    allowed, retry_after = consume_rate_limit(
        db,
        policy="ninja_hosted_kyc_account",
        client_host=f"user:{current_user.id}",
        limit=3,
        window_seconds=3600,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many identity-verification attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    if settings.ninja_api_key is None or not settings.ninja_api_key.get_secret_value():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Identity verification is temporarily unavailable.",
        )

    if identity_type == NigerianIdentityType.BVN:
        flow_id = settings.ninja_bvn_flow_id
    else:
        flow_id = settings.ninja_nin_flow_id
    if not flow_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The selected identity-verification journey is not configured.",
        )

    locked_user = db.scalar(
        select(User).where(User.id == current_user.id).with_for_update()
    )
    latest = db.scalar(
        select(VerificationRecord)
        .where(VerificationRecord.user_id == current_user.id)
        .order_by(VerificationRecord.created_at.desc(), VerificationRecord.id.desc())
        .limit(1)
    )

    if latest is not None:
        if latest.status == VerificationStatus.APPROVED and (
            not latest.liveness_required
            or latest.liveness_status == LivenessStatus.APPROVED
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Your identity verification is already approved.",
            )
        if latest.status in {
            VerificationStatus.IN_PROGRESS,
            VerificationStatus.PENDING_REVIEW,
            VerificationStatus.NOT_STARTED,
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An identity-verification workflow is already active.",
            )
        if latest.status == VerificationStatus.ACTION_REQUIRED:
            latest.status = VerificationStatus.REVERIFICATION_REQUIRED

    verification = VerificationRecord(
        user_id=locked_user.id,
        country_code="NG",
        identity_type=IdentityType(identity_type.value),
        status=VerificationStatus.IN_PROGRESS,
        provider_name="ninja",
        provider_status="hosted_link_requested",
        liveness_required=True,
        liveness_status=LivenessStatus.IN_PROGRESS,
        submitted_at=utc_now(),
    )
    db.add(verification)
    db.commit()
    db.refresh(verification)

    customer_reference = f"ps-{locked_user.id}-{verification.id}"
    provider = NinjaIdentityProvider(
        secret_key=settings.ninja_api_key.get_secret_value(),
        base_url=settings.ninja_base_url,
    )
    try:
        link = provider.create_hosted_link(
            flow_id=flow_id,
            customer_name=f"{locked_user.first_name} {locked_user.last_name}",
            customer_email=locked_user.email,
            customer_reference=customer_reference,
            first_name=locked_user.first_name,
            last_name=locked_user.last_name,
        )
    except NinjaProviderError:
        verification.status = VerificationStatus.PENDING_REVIEW
        verification.provider_status = "link_creation_unknown"
        verification.failure_reason_code = "provider_unavailable"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The identity provider could not confirm link creation. Contact support before retrying.",
        )

    verification.provider_reference = link["verification_id"]
    verification.provider_customer_reference = customer_reference
    verification.provider_status = "hosted_link_created"
    db.commit()
    db.refresh(verification)

    return HostedVerificationLinkResponse(
        verification=VerificationRecordResponse.model_validate(verification),
        verification_url=link["url"],
        expires_at=link["expires_at"],
        sandbox=link["sandbox"],
        message="Continue your identity and liveness checks using the secure Ninja link.",
    )
