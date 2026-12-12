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
from app.services.notifications import create_notification

router = APIRouter(prefix="/webhooks/dojah", tags=["Dojah KYC Webhooks"])


def verify_dojah_signature(
    raw_body: bytes,
    received_signature: str | None,
    webhook_secret: str,
    received_signature_v2: str | None = None,
    api_secret: str = "",
) -> bool:
    """Verify either documented Dojah signature format in constant time."""
    if received_signature and webhook_secret:
        expected = hmac.new(
            webhook_secret.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        if hmac.compare_digest(expected, received_signature):
            return True

    # Dojah's v2 signature is SHA256(api_secret), not HMAC and not the
    # subscription webhook secret. Keep the two credentials distinct.
    if received_signature_v2 and api_secret:
        expected_v2 = hashlib.sha256(api_secret.encode("utf-8")).hexdigest()
        if hmac.compare_digest(expected_v2, received_signature_v2):
            return True

    return False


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
    x_dojah_signature_v2: str | None = Header(
        default=None,
        alias="x-dojah-signature-v2",
    ),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    webhook_secret = (
        settings.dojah_webhook_secret.get_secret_value()
        if settings.dojah_webhook_secret
        else ""
    )
    api_secret = (
        settings.dojah_secret_key.get_secret_value()
        if settings.dojah_secret_key
        else ""
    )
    if not verify_dojah_signature(
        raw_body,
        x_dojah_signature,
        webhook_secret,
        x_dojah_signature_v2,
        api_secret,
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

    received_widget_id = event.get("widget_id")
    if (
        (received_widget_id is not None and received_widget_id != expected_widget_id)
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

    # Dojah documents Completed as a terminal provider event, even when the
    # result requires manual review on our side.
    if record.provider_status == "Completed":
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
        # Dojah's KYC widget payload uses one data key per configured flow
        # step. The government-ID step is commonly "id"; retain aliases for
        # widget configurations that name it "government_data", "bvn" or "nin".
        # BVN/NIN government-data lookup and liveness are separate checks.
        # A generic document-upload "id" step must never substitute for the
        # government-data result.
        government_data = data.get("government_data")
        government_data_payload = (
            government_data.get("data")
            if isinstance(government_data, dict)
            else None
        )
        identity_key = record.identity_type.value
        identity_result_present = (
            isinstance(government_data_payload, dict)
            and identity_key in government_data_payload
        )
        identity_check_succeeded = (
            _step_succeeded(data, "government_data")
            and identity_result_present
        )
        selfie_check_succeeded = _step_succeeded(data, "selfie")

        # A completed session is not necessarily a successful verification.
        # Every returned step with an explicit status must pass; steps without
        # a status (for example, optional document metadata) are not decisions.
        configured_steps_succeeded = all(
            step.get("status") is True
            for step in data.values()
            if isinstance(step, dict) and "status" in step
        )
        aml_result = event.get("aml")
        aml_check_succeeded = not (
            isinstance(aml_result, dict) and aml_result.get("status") is False
        )

        if (
            event.get("status") is True
            and identity_check_succeeded
            and selfie_check_succeeded
            and configured_steps_succeeded
            and aml_check_succeeded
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

    final_result = record.status in {
        VerificationStatus.APPROVED,
        VerificationStatus.REJECTED,
        VerificationStatus.ACTION_REQUIRED,
        VerificationStatus.REVERIFICATION_REQUIRED,
    }
    if final_result:
        result_copy = {
            VerificationStatus.APPROVED: (
                "Identity verification approved",
                "Your identity verification was approved. You can continue with the next eligible setup step.",
            ),
            VerificationStatus.REJECTED: (
                "Identity verification unsuccessful",
                "Your identity verification was not approved. Please review the next steps in PaySplit.",
            ),
            VerificationStatus.ACTION_REQUIRED: (
                "Action required for identity verification",
                "Your identity verification needs further action. Please open PaySplit to review the next steps.",
            ),
            VerificationStatus.REVERIFICATION_REQUIRED: (
                "Identity reverification required",
                "PaySplit requires you to complete identity reverification. Please open the app to continue.",
            ),
        }[record.status]
        create_notification(
            db,
            user_id=record.user_id,
            notification_type="verification_result",
            title=result_copy[0],
            body=result_copy[1],
            deduplication_key=f"verification_result:{record.id}:{record.status.value}",
            data={
                "verification_record_id": record.id,
                "status": record.status.value,
            },
        )

    db.commit()
    return {"accepted": True, "duplicate": False}
