import hashlib
import hmac
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.verification import (
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)

router = APIRouter(prefix="/webhooks/ninja", tags=["Ninja KYC Webhooks"])


def _configured_flow(flow_id: str):
    if flow_id == settings.ninja_nin_flow_id:
        secret = settings.ninja_nin_webhook_secret
        return secret.get_secret_value() if secret else None
    if flow_id == settings.ninja_bvn_flow_id:
        secret = settings.ninja_bvn_webhook_secret
        return secret.get_secret_value() if secret else None
    return None


def _verify_signature(raw_body: bytes, received: str, secret: str) -> bool:
    expected = "hmac-sha256=" + hmac.new(
        secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, received)


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def receive_ninja_kyc_webhook(
    request: Request,
    x_ninja_signature: str | None = Header(default=None, alias="X-Ninja-Signature"),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    try:
        event = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid webhook payload.")

    if not isinstance(event, dict) or event.get("event") != "verification.completed":
        raise HTTPException(status_code=400, detail="Unsupported Ninja webhook event.")
    data = event.get("data")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid Ninja webhook payload.")

    flow_id = data.get("flow_id")
    secret = _configured_flow(flow_id) if isinstance(flow_id, str) else None
    if not secret or not x_ninja_signature or not _verify_signature(
        raw_body, x_ninja_signature, secret
    ):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")

    event_id = event.get("event_id")
    verification_id = data.get("verification_id")
    customer_reference = data.get("customer_ref")
    outcome = data.get("outcome")
    if not all(isinstance(value, str) and value for value in (
        event_id, verification_id, customer_reference, outcome
    )):
        raise HTTPException(status_code=400, detail="Incomplete Ninja webhook event.")

    try:
        if db.scalar(
            select(VerificationRecord.id).where(
                VerificationRecord.provider_event_id == event_id
            )
        ):
            return {"accepted": True, "duplicate": True}

        record = db.scalar(
            select(VerificationRecord)
            .where(
                VerificationRecord.provider_name == "ninja",
                VerificationRecord.provider_reference == verification_id,
                VerificationRecord.provider_customer_reference == customer_reference,
            )
            .with_for_update()
        )
        if record is None:
            # Do not create or approve a record from an uncorrelated provider event.
            raise HTTPException(status_code=404, detail="Verification session not found.")

        expected_flow = (
            settings.ninja_nin_flow_id
            if record.identity_type.value == "nin"
            else settings.ninja_bvn_flow_id
        )
        if flow_id != expected_flow:
            raise HTTPException(status_code=409, detail="Ninja flow does not match the verification.")
        if data.get("id_type") != record.identity_type.value:
            raise HTTPException(status_code=409, detail="Ninja identity type does not match the verification.")
        expected_sandbox = "sandbox" in settings.ninja_base_url
        if data.get("sandbox") is not expected_sandbox:
            raise HTTPException(status_code=409, detail="Ninja environment does not match the configured environment.")

        if record.status in {
            VerificationStatus.APPROVED,
            VerificationStatus.REJECTED,
            VerificationStatus.REVERIFICATION_REQUIRED,
        }:
            record.provider_event_id = event_id
            db.commit()
            return {"accepted": True, "duplicate": False, "already_final": True}

        record.provider_event_id = event_id
        record.provider_status = outcome
        record.decision_at = datetime.now(timezone.utc)

        if outcome == "verified":
            record.status = VerificationStatus.APPROVED
            record.liveness_status = LivenessStatus.APPROVED
            record.failure_reason_code = None
        elif outcome == "review":
            record.status = VerificationStatus.PENDING_REVIEW
            record.liveness_status = LivenessStatus.PENDING_REVIEW
            record.failure_reason_code = None
        elif outcome in {
            "mismatch", "not_found", "underage", "face_mismatch", "liveness_failed"
        }:
            record.status = VerificationStatus.REJECTED
            record.liveness_status = LivenessStatus.REJECTED
            record.failure_reason_code = outcome
        else:
            record.status = VerificationStatus.PENDING_REVIEW
            record.liveness_status = LivenessStatus.PENDING_REVIEW
            record.failure_reason_code = "unmapped_provider_outcome"

        db.commit()
        return {"accepted": True, "duplicate": False}
    except IntegrityError:
        db.rollback()
        # Unique provider event ID makes concurrent webhook delivery idempotent.
        return {"accepted": True, "duplicate": True}
