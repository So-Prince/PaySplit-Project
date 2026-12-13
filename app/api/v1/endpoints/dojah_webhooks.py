import hashlib
import hmac
import json
import logging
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

logger = logging.getLogger(__name__)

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
    # The unguessable reference_id is the primary correlation key. Dojah's
    # webhook documentation guarantees it, while metadata, widget_id and
    # id_type may vary by published flow/version. Validate these fields when
    # Dojah includes them, but do not reject a correctly signed event merely
    # because optional context fields are omitted.
    # A valid HMAC plus the high-entropy reference_id securely identifies the
    # session. Metadata is optional provider context and may be transformed or
    # omitted by different EasyOnboard flow versions, so never reject a signed
    # event solely because customer_id is absent or differs.
    if metadata is not None:
        metadata_is_dict = isinstance(metadata, dict)
        metadata_customer_id_matches = (
            metadata_is_dict
            and metadata.get("customer_id") == record.provider_customer_reference
        )
        if not metadata_customer_id_matches:
            logger.warning(
                "Dojah webhook metadata differs from SDK session context",
                extra={
                    "reference_id": reference_id,
                    "metadata_is_dict": metadata_is_dict,
                    "metadata_customer_id_present": (
                        metadata_is_dict and "customer_id" in metadata
                    ),
                    "metadata_customer_id_matches": False,
                },
            )

    received_widget_id = event.get("widget_id")
    received_identity_type = event.get("id_type")
    widget_id_matches = (
        received_widget_id is None or received_widget_id == expected_widget_id
    )
    identity_type_matches = (
        received_identity_type is None
        or str(received_identity_type).lower() == record.identity_type.value
    )
    if not widget_id_matches or not identity_type_matches:
        logger.warning(
            "Dojah webhook widget context mismatch",
            extra={
                "reference_id": reference_id,
                "widget_id_present": received_widget_id is not None,
                "widget_id_matches": widget_id_matches,
                "identity_type_present": received_identity_type is not None,
                "identity_type_matches": identity_type_matches,
            },
        )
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
        identity_step_names = (
            "id",
            "government_data",
            record.identity_type.value,
        )
        identity_check_succeeded = any(
            _step_succeeded(data, step_name)
            for step_name in identity_step_names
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
        aml_screening_passed = (
            isinstance(aml_result, dict) and aml_result.get("status") is True
        )
        aml_screening_failed = (
            isinstance(aml_result, dict) and aml_result.get("status") is False
        )
        is_sandbox = (
            settings.dojah_env == "sandbox"
            and settings.app_env.lower() not in {"production", "prod"}
        )

        # Sandbox AML is deliberately recorded as NOT_TESTED. It is not
        # represented as a pass, and cannot change production behaviour.
        # Production remains fail-closed: explicit AML pass is required;
        # negative or missing evidence goes to compliance review.
        if is_sandbox:
            record.aml_status = "not_tested"
        elif aml_screening_passed:
            record.aml_status = "passed"
        elif aml_screening_failed:
            record.aml_status = "failed"
        else:
            record.aml_status = "not_tested"

        if (
            event.get("status") is True
            and identity_check_succeeded
            and selfie_check_succeeded
            and configured_steps_succeeded
            and (is_sandbox or aml_screening_passed)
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
            if not is_sandbox and aml_screening_failed:
                record.failure_reason_code = "aml_screening_review_required"
            elif not is_sandbox and not aml_screening_passed:
                record.failure_reason_code = "aml_screening_evidence_missing"
            else:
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
