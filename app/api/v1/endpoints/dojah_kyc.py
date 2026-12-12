import logging
from datetime import datetime, timezone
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
from app.providers.dojah_identity import (
    DojahIdentityProvider,
    DojahProviderError,
)
from app.schemas.verification import (
    HostedVerificationLinkResponse,
    VerificationRecordResponse,
)
from app.services.rate_limiting import consume_rate_limit, rate_limit

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/verification", tags=["Identity Verification"])


def _latest_dojah_verification(db: Session, user_id: int) -> VerificationRecord | None:
    statement = (
        select(VerificationRecord)
        .where(
            VerificationRecord.user_id == user_id,
            VerificationRecord.provider_name == "dojah",
        )
        .order_by(
            VerificationRecord.created_at.desc(),
            VerificationRecord.id.desc(),
        )
        .limit(1)
    )
    return db.scalar(statement)


@router.post(
    "/hosted-link",
    response_model=HostedVerificationLinkResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_dojah_link(
    identity_type: Literal["bvn"],
    retry_existing: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    _ip_limit: None = Depends(
        rate_limit("dojah_kyc_ip", limit=10, window_seconds=3600)
    ),
):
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

    if current_user.country_code.upper() != "NG":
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

    app_id = settings.dojah_app_id or ""
    secret_key = (
        settings.dojah_secret_key.get_secret_value()
        if settings.dojah_secret_key
        else ""
    )
    # Only the published BVN EasyOnboard widget is currently enabled.
    # NIN remains intentionally unavailable until its Dojah flow is corrected
    # and separately published/configured.
    widget_id = settings.dojah_bvn_widget_id
    if not all((app_id, secret_key, widget_id)):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dojah KYC journey is not configured.",
        )

    user = db.scalar(
        select(User).where(User.id == current_user.id).with_for_update()
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="The authenticated account is no longer available.",
        )

    latest = _latest_dojah_verification(db, user.id)
    record = None
    if latest is not None:
        if (
            latest.status == VerificationStatus.APPROVED
            and latest.liveness_status == LivenessStatus.APPROVED
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="KYC is already approved.",
            )

        if latest.status in {
            VerificationStatus.IN_PROGRESS,
            VerificationStatus.PENDING_REVIEW,
            VerificationStatus.NOT_STARTED,
        }:
            # Retry only explicit provider rejections with no provider session.
            retryable_rejection_codes = {
                "provider_authentication_failed",
                "provider_access_denied",
                "provider_auth_rejected",  # legacy records
            }
            retryable_provider_rejection = (
                latest.status == VerificationStatus.NOT_STARTED
                and latest.provider_status == "initiation_rejected"
                and latest.failure_reason_code in retryable_rejection_codes
                and latest.provider_reference is None
            )
            retryable_legacy_failure = (
                latest.status == VerificationStatus.PENDING_REVIEW
                and latest.provider_status == "initiation_unknown"
                and latest.failure_reason_code in {
                    "provider_auth_rejected",
                    "provider_unavailable",
                }
                and latest.provider_reference is None
            )
            if not (
                retry_existing
                and (retryable_provider_rejection or retryable_legacy_failure)
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A Dojah KYC workflow is already active.",
                )
            record = latest
            record.status = VerificationStatus.NOT_STARTED
            record.provider_status = "retry_requested"
            record.failure_reason_code = None
            record.liveness_status = LivenessStatus.NOT_STARTED
            record.submitted_at = None
        elif retry_existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="There is no eligible failed Dojah session to retry.",
            )
        elif latest.status in {
            VerificationStatus.ACTION_REQUIRED,
            VerificationStatus.REJECTED,
            VerificationStatus.REVERIFICATION_REQUIRED,
        }:
            latest.status = VerificationStatus.REVERIFICATION_REQUIRED

    if record is None:
        record = VerificationRecord(
            user_id=user.id,
            country_code="NG",
            identity_type=IdentityType(identity_type),
            status=VerificationStatus.NOT_STARTED,
            provider_name="dojah",
            provider_status="session_requested",
            liveness_required=True,
            liveness_status=LivenessStatus.NOT_STARTED,
            submitted_at=None,
        )
        db.add(record)
        db.commit()
        db.refresh(record)

    customer_reference = (
        record.provider_customer_reference or f"paysplit-{user.id}-{record.id}"
    )
    record.provider_customer_reference = customer_reference
    record.provider_status = "session_requested"
    db.commit()
    provider = DojahIdentityProvider(
        app_id=app_id,
        secret_key=secret_key,
        base_url=settings.dojah_base_url,
    )

    try:
        session = provider.initiate_verification(
            widget_id=widget_id,
            identity_type=identity_type,
            first_name=user.first_name or "",
            last_name=user.last_name or "",
            customer_reference=customer_reference,
        )
    except DojahProviderError as exc:
        if exc.status_code in {401, 403}:
            record.status = VerificationStatus.NOT_STARTED
            record.provider_status = "initiation_rejected"
            if exc.status_code == 401:
                record.failure_reason_code = "provider_authentication_failed"
            else:
                record.failure_reason_code = "provider_access_denied"
        else:
            # A timeout or server-side error can be ambiguous: Dojah may have
            # created a session before the response was lost. Do not auto-retry.
            record.status = VerificationStatus.PENDING_REVIEW
            record.provider_status = "initiation_unknown"
            record.failure_reason_code = "provider_unavailable"

        record.liveness_status = LivenessStatus.NOT_STARTED
        record.submitted_at = None
        db.commit()

        # These fields are allowlisted by the adapter. Never log response bodies,
        # identity details, credentials, or arbitrary provider error messages.
        logger.warning(
            "Dojah KYC initiation failed: http_status=%s provider_code=%s request_id=%s",
            exc.status_code,
            exc.provider_code,
            exc.request_id,
        )

        if exc.status_code == 401:
            detail = "Dojah rejected the configured API credentials. Verification was not started."
        elif exc.status_code == 403:
            detail = "Dojah denied access to this KYC application or workflow. Verification was not started."
        else:
            detail = "Dojah could not confirm session creation. Do not retry until the provider response is reviewed."

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=detail,
        ) from exc

    record.provider_reference = session["reference_id"]
    record.provider_customer_reference = customer_reference
    record.status = VerificationStatus.IN_PROGRESS
    record.liveness_status = LivenessStatus.IN_PROGRESS
    record.submitted_at = datetime.now(timezone.utc)
    record.failure_reason_code = None
    record.provider_status = "hosted_link_created"
    db.commit()
    db.refresh(record)

    return HostedVerificationLinkResponse(
        verification=VerificationRecordResponse.model_validate(record),
        verification_url=session["url"],
        expires_at=None,
        sandbox=session["sandbox"],
        message="Continue BVN verification and selfie/liveness on Dojah.",
    )
