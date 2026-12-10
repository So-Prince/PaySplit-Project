from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.payout import (
    PayoutAttempt,
    PayoutAttemptStatus,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.services.payout_accounting import (
    PayoutAccountingError,
    fail_reserved_payout,
)


class PayoutAttemptError(Exception):
    """Raised when a payout-attempt state transition is invalid."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def start_payout_attempt(
    db: Session,
    *,
    payout_transfer_id: int,
    now: datetime | None = None,
) -> PayoutAttempt:
    """
    Persist a STARTED attempt before any provider network request.

    The caller must commit this transaction before calling the provider.
    An UNKNOWN attempt blocks another initiation until reconciliation.
    """
    payout = db.scalar(
        select(PayoutTransfer)
        .where(PayoutTransfer.id == payout_transfer_id)
        .with_for_update()
    )
    if payout is None:
        raise PayoutAttemptError("Payout transfer was not found.")
    if payout.status not in {PayoutTransferStatus.CREATED, PayoutTransferStatus.QUEUED}:
        raise PayoutAttemptError(
            "Only a newly queued payout can start a provider attempt."
        )

    existing_unknown = db.scalar(
        select(PayoutAttempt.id).where(
            PayoutAttempt.payout_transfer_id == payout.id,
            PayoutAttempt.status.in_(
                [PayoutAttemptStatus.STARTED, PayoutAttemptStatus.UNKNOWN]
            ),
        ).limit(1)
    )
    if existing_unknown is not None:
        raise PayoutAttemptError(
            "An unresolved provider attempt already exists; reconcile before retrying."
        )

    number = int(
        db.scalar(
            select(func.coalesce(func.max(PayoutAttempt.attempt_number), 0)).where(
                PayoutAttempt.payout_transfer_id == payout.id
            )
        )
        or 0
    ) + 1
    attempt = PayoutAttempt(
        payout_transfer_id=payout.id,
        provider=payout.provider,
        attempt_number=number,
        idempotency_key=f"{payout.idempotency_key}:attempt:{number}",
        status=PayoutAttemptStatus.STARTED,
        request_metadata={
            "reference": payout.transfer_reference,
            "amount_minor": payout.amount_minor,
            "currency_code": payout.currency_code,
        },
        started_at=now or utc_now(),
    )
    payout.status = PayoutTransferStatus.PROCESSING
    db.add(attempt)
    db.flush()
    return attempt


def record_payout_attempt_accepted(
    db: Session,
    *,
    attempt_id: int,
    provider_transfer_code: str | None,
    response_metadata: dict | None = None,
    provider_fee_minor: int = 0,
    now: datetime | None = None,
) -> PayoutAttempt:
    attempt, payout = _load_attempt_and_payout(db, attempt_id)
    if provider_fee_minor < 0:
        raise PayoutAttemptError("Provider fee cannot be negative.")
    if attempt.status == PayoutAttemptStatus.ACCEPTED:
        return attempt
    if attempt.status != PayoutAttemptStatus.STARTED:
        raise PayoutAttemptError("Only a started attempt can be accepted.")
    attempt.status = PayoutAttemptStatus.ACCEPTED
    attempt.provider_transfer_code = provider_transfer_code
    attempt.response_metadata = _safe_metadata(response_metadata)
    attempt.finished_at = now or utc_now()
    payout.provider_transfer_code = provider_transfer_code or payout.provider_transfer_code
    if payout.status not in {
        PayoutTransferStatus.SUCCESSFUL,
        PayoutTransferStatus.FAILED,
        PayoutTransferStatus.REVERSED,
    }:
        payout.provider_fee_minor = provider_fee_minor
        payout.status = PayoutTransferStatus.PENDING
    db.flush()
    return attempt


def record_payout_attempt_rejected(
    db: Session,
    *,
    attempt_id: int,
    error_code: str,
    error_message: str,
    response_metadata: dict | None = None,
    now: datetime | None = None,
) -> PayoutAttempt:
    attempt, payout = _load_attempt_and_payout(db, attempt_id)
    if attempt.status == PayoutAttemptStatus.REJECTED:
        return attempt
    if attempt.status != PayoutAttemptStatus.STARTED:
        raise PayoutAttemptError("Only a started attempt can be definitively rejected.")
    terminal_payout = payout.status in {
        PayoutTransferStatus.SUCCESSFUL,
        PayoutTransferStatus.FAILED,
        PayoutTransferStatus.REVERSED,
    }
    attempt.status = (
        PayoutAttemptStatus.UNKNOWN if terminal_payout
        else PayoutAttemptStatus.REJECTED
    )
    attempt.error_code = (
        "provider_response_conflicts_with_final_state" if terminal_payout
        else (error_code or "provider_rejected")
    )[:100]
    attempt.error_message = (
        "Provider response conflicted with a payout state already confirmed by reconciliation."
        if terminal_payout
        else (error_message or "Provider rejected transfer.")
    )[:500]
    attempt.response_metadata = _safe_metadata(response_metadata)
    attempt.finished_at = now or utc_now()
    if not terminal_payout:
        fail_reserved_payout(
            db,
            payout_transfer_id=payout.id,
            failure_code=attempt.error_code,
            failure_message=attempt.error_message,
        )
    db.flush()
    return attempt


def record_payout_attempt_unknown(
    db: Session,
    *,
    attempt_id: int,
    error_code: str,
    error_message: str,
    response_metadata: dict | None = None,
    now: datetime | None = None,
) -> PayoutAttempt:
    attempt, payout = _load_attempt_and_payout(db, attempt_id)
    if attempt.status == PayoutAttemptStatus.UNKNOWN:
        return attempt
    if attempt.status != PayoutAttemptStatus.STARTED:
        raise PayoutAttemptError("Only a started attempt can become unknown.")
    attempt.status = PayoutAttemptStatus.UNKNOWN
    attempt.error_code = (error_code or "provider_outcome_unknown")[:100]
    attempt.error_message = (
        error_message or "Provider outcome requires reconciliation."
    )[:500]
    attempt.response_metadata = _safe_metadata(response_metadata)
    attempt.finished_at = now or utc_now()
    if payout.status not in {
        PayoutTransferStatus.SUCCESSFUL,
        PayoutTransferStatus.FAILED,
        PayoutTransferStatus.REVERSED,
    }:
        payout.status = PayoutTransferStatus.UNKNOWN
        payout.failure_code = attempt.error_code
        payout.failure_message = attempt.error_message
    db.flush()
    return attempt


def _load_attempt_and_payout(
    db: Session, attempt_id: int
) -> tuple[PayoutAttempt, PayoutTransfer]:
    attempt = db.scalar(
        select(PayoutAttempt)
        .where(PayoutAttempt.id == attempt_id)
        .with_for_update()
    )
    if attempt is None:
        raise PayoutAttemptError("Payout attempt was not found.")
    payout = db.scalar(
        select(PayoutTransfer)
        .where(PayoutTransfer.id == attempt.payout_transfer_id)
        .with_for_update()
    )
    if payout is None:
        raise PayoutAttemptError("Payout transfer was not found.")
    return attempt, payout


def _safe_metadata(value: dict | None) -> dict | None:
    if value is None:
        return None
    # Provider responses are intentionally allow-listed. Never persist raw
    # response bodies, account details, authorization headers, or secrets.
    allowed = {
        "reference",
        "transfer_code",
        "status",
        "amount",
        "currency",
        "message",
        "gateway_response",
        "fee",
    }
    return {
        str(key): item
        for key, item in value.items()
        if key in allowed and isinstance(item, (str, int, float, bool, type(None)))
    }
