import hashlib
import hmac
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.verification import (
    LivenessStatus,
    VerificationRecord,
    VerificationStatus,
)

router = APIRouter(prefix="/webhooks/dojah", tags=["Dojah KYC Webhooks"])


def verify_dojah_signature(
    raw_body: bytes,
    received_signature: str | None,
    secret: str,
) -> bool:
    """Verify Dojah's bare-hex HMAC-SHA256 over the exact raw request body."""
    if not received_signature or not secret:
        return False

    expected = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, received_signature)


def _step_succeeded(data: dict, step_name: str) -> bool:
    step = data.get(step_name)
    return isinstance(step, dict) and step.get("status") is True


@router.post("", status_code=200)
async def receive_dojah_webhook(
    request: Request,
    x_dojah_signature: str | None = Header(
        default=None,
        alias="x-dojah-signature",
    ),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    webhook_secret = (
        settings.dojah_webhook_secret.get_secret_value()
        if settings.dojah_webhook_secret
        else ""
    )
    if not verify_dojah_signature(
        raw_body,
        x_dojah_signature,
        webhook_secret,
    ):
        raise HTTPException(401, "Invalid Dojah webhook signature.")

    try:
        event = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "Invalid webhook payload.") from exc

    if not isinstance(event, dict):
        raise HTTPException(400, "Invalid webhook payload.")

    reference_id = event.get("reference_id")
    verification_state = event.get("verification_status")
    if (
        not isinstance(reference_id, str)
        or not reference_id
        or not isinstance(verification_state, str)
    ):
        raise HTTPException(400, "Incomplete Dojah event.")

    record = db.scalar(
        select(VerificationRecord)
        .where(
            VerificationRecord.provider_name == "dojah",
            VerificationRecord.provider_reference == reference_id,
        )
        .with_for_update()
    )
    if record is None:
        raise HTTPException(404, "KYC session not found.")

    metadata = event.get("metadata")
    expected_widget_id = (
        settings.dojah_bvn_widget_id
        if record.identity_type.value == "bvn"
        else settings.dojah_nin_widget_id
    )
    if (
        not isinstance(metadata, dict)
        or metadata.get("customer_id") != record.provider_customer_reference
    ):
        raise HTTPException(409, "KYC correlation mismatch.")

    if (
        event.get("widget_id") != expected_widget_id
        or str(event.get("id_type") or "").lower() != record.identity_type.value
    ):
        raise HTTPException(409, "KYC widget or identity type mismatch.")

    event_digest = hashlib.sha256(raw_body).hexdigest()
    if record.provider_event_id == event_digest:
        return {"accepted": True, "duplicate": True}

    # These states are terminal for this provider session. A new attempt gets
    # a new reference, so late deliveries from this session cannot reopen it.
    terminal_states = {
        VerificationStatus.APPROVED,
        VerificationStatus.REJECTED,
        VerificationStatus.ACTION_REQUIRED,
        VerificationStatus.REVERIFICATION_REQUIRED,
    }
    if record.status in terminal_states:
        return {"accepted": True, "already_final": True}

    # Provider deliveries may arrive out of order. An Ongoing event must never
    # regress a session that has already reached Pending or Completed.
    if (
        record.status == VerificationStatus.PENDING_REVIEW
        and verification_state == "Ongoing"
    ):
        return {"accepted": True, "stale": True}

    data = event.get("data")
    if not isinstance(data, dict):
        data = {}

    record.provider_event_id = event_digest
    record.provider_status = verification_state[:100]
    record.decision_at = datetime.now(timezone.utc)

    if verification_state == "Ongoing":
        record.status = VerificationStatus.IN_PROGRESS
        record.liveness_status = LivenessStatus.IN_PROGRESS

    elif verification_state == "Pending":
        record.status = VerificationStatus.PENDING_REVIEW
        record.liveness_status = LivenessStatus.PENDING_REVIEW

    elif verification_state == "Abandoned":
        record.status = VerificationStatus.ACTION_REQUIRED
        record.liveness_status = LivenessStatus.ACTION_REQUIRED
        record.failure_reason_code = "verification_abandoned"

    elif verification_state == "Failed":
        record.status = VerificationStatus.REJECTED
        record.liveness_status = LivenessStatus.REJECTED
        record.failure_reason_code = "provider_verification_failed"

    elif verification_state == "Completed":
        government_step = data.get("government_data")
        government_data = (
            government_step.get("data")
            if isinstance(government_step, dict)
            else None
        )
        identity_result = (
            government_data.get(record.identity_type.value)
            if isinstance(government_data, dict)
            else None
        )
        government_check_succeeded = (
            _step_succeeded(data, "government_data")
            and isinstance(identity_result, dict)
            and isinstance(identity_result.get("entity"), dict)
        )
        selfie_check_succeeded = _step_succeeded(data, "selfie")

        if (
            event.get("status") is True
            and government_check_succeeded
            and selfie_check_succeeded
        ):
            record.status = VerificationStatus.APPROVED
            record.liveness_status = LivenessStatus.APPROVED
            record.failure_reason_code = None
        elif data.get("selfie") is not None and not selfie_check_succeeded:
            record.status = VerificationStatus.REJECTED
            record.liveness_status = LivenessStatus.REJECTED
            record.failure_reason_code = "liveness_failed"
        else:
            record.status = VerificationStatus.PENDING_REVIEW
            record.liveness_status = LivenessStatus.PENDING_REVIEW
            record.failure_reason_code = "incomplete_provider_evidence"

    else:
        record.status = VerificationStatus.PENDING_REVIEW
        record.liveness_status = LivenessStatus.PENDING_REVIEW
        record.failure_reason_code = "unmapped_provider_status"

    db.commit()
    return {"accepted": True, "duplicate": False}
