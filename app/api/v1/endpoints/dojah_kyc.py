import logging
import secrets
from typing import Literal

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
from app.schemas.verification import (
    DojahSDKSessionResponse,
    VerificationRecordResponse,
)
from app.services.rate_limiting import consume_rate_limit, rate_limit

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/verification", tags=["Identity Verification"])


def _latest_dojah_verification(db: Session, user_id: int) -> VerificationRecord | None:
    return db.scalar(
        select(VerificationRecord)
        .where(
            VerificationRecord.user_id == user_id,
            VerificationRecord.provider_name == "dojah",
        )
        .order_by(VerificationRecord.created_at.desc(), VerificationRecord.id.desc())
        .limit(1)
    )


@router.post(
    "/sdk-session",
    response_model=DojahSDKSessionResponse,
    status_code=status.HTTP_200_OK,
)
def create_dojah_sdk_session(
    identity_type: Literal["bvn"],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    _ip_limit: None = Depends(
        rate_limit("dojah_kyc_ip", limit=10, window_seconds=3600)
    ),
):
    """Issue a short-lived app-side correlation context for the published Dojah SDK flow.

    The browser launches EasyOnboard using the public app configuration. The
    secret API key is never returned to the client and no identity data is
    submitted to Dojah by this endpoint.
    """
    if not current_user.is_active or not current_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An active, email-verified account is required.",
        )

    if (
        current_user.profile_completed_at is None
        or not all(
            (
                current_user.first_name,
                current_user.last_name,
                current_user.country_code,
                current_user.phone_number,
            )
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Complete your profile before KYC.",
        )

    if (current_user.country_code or "").upper() != "NG":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nigerian KYC is available only for Nigerian profiles.",
        )

    allowed, retry_after = consume_rate_limit(
        db,
        policy="dojah_kyc_user",
        client_host=f"user:{current_user.id}",
        limit=3,
        window_seconds=3600,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many KYC attempts.",
            headers={"Retry-After": str(retry_after)},
        )

    app_id = (settings.dojah_app_id or "").strip()
    public_key = (settings.dojah_public_key or "").strip()
    widget_id = (settings.dojah_bvn_widget_id or "").strip()
    if not all((app_id, public_key, widget_id)):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dojah EasyOnboard SDK is not fully configured.",
        )

    user = db.scalar(
        select(User).where(User.id == current_user.id).with_for_update()
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="The authenticated account is no longer available.",
        )

    record = _latest_dojah_verification(db, user.id)
    if record is not None and record.status == VerificationStatus.APPROVED:
        detail = (
            "KYC is already approved."
            if record.liveness_status == LivenessStatus.APPROVED
            else "The approved KYC record requires manual reconciliation."
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=detail,
        )

    if record is not None and record.status in {
        VerificationStatus.IN_PROGRESS,
        VerificationStatus.PENDING_REVIEW,
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A Dojah KYC workflow is already active.",
        )

    if record is None or record.status in {
        VerificationStatus.REJECTED,
        VerificationStatus.ACTION_REQUIRED,
        VerificationStatus.REVERIFICATION_REQUIRED,
    } or (
        record.status == VerificationStatus.NOT_STARTED
        and record.provider_status != "sdk_session_issued"
    ):
        record = VerificationRecord(
            user_id=user.id,
            country_code="NG",
            identity_type=IdentityType(identity_type),
            status=VerificationStatus.NOT_STARTED,
            provider_name="dojah",
            provider_status="sdk_session_issued",
            liveness_required=True,
            liveness_status=LivenessStatus.NOT_STARTED,
            submitted_at=None,
        )
        db.add(record)
        db.flush()

        # This stable opaque reference is supplied to the SDK and returned
        # unchanged in Dojah's webhook, allowing secure record correlation.
        customer_reference = secrets.token_urlsafe(24)
        record.provider_customer_reference = customer_reference
        record.provider_reference = customer_reference
        db.commit()
        db.refresh(record)
    else:
        customer_reference = record.provider_customer_reference
        if not customer_reference or record.provider_reference != customer_reference:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The existing KYC session cannot be resumed. Contact support.",
            )

    verification_url = (
        "https://identity.dojah.io/?"
        f"widget_id={widget_id}&reference_id={customer_reference}"
    )

    return DojahSDKSessionResponse(
        verification=VerificationRecordResponse.model_validate(record),
        app_id=app_id,
        public_key=public_key,
        widget_id=widget_id,
        reference_id=customer_reference,
        verification_url=verification_url,
        email=user.email,
        metadata={"customer_id": customer_reference},
        sandbox=settings.dojah_env == "sandbox",
        message="Launch the published Dojah EasyOnboard flow with this session configuration.",
    )
