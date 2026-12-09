from datetime import datetime, timezone

from sqlalchemy import select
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
    settle_successful_payout,
)
from app.services.payout_providers import ProviderTransfer


class PayoutReconciliationError(Exception):
    """Raised when provider evidence cannot safely reconcile a payout."""


_PENDING_PROVIDER_STATUSES = {
    "pending",
    "otp",
    "received",
    "queued",
    "blocked",
}


def apply_verified_transfer(
    db: Session,
    *,
    payout_transfer_id: int,
    provider_transfer: ProviderTransfer,
) -> PayoutTransfer:
    """
    Apply a transfer status obtained from Paystack's authenticated verify API.

    The provider call must happen before entering this database transaction.
    This function validates the immutable reference, amount and currency
    before making any ledger or payout-state transition. The caller owns
    commit/rollback.
    """
    payout = db.scalar(
        select(PayoutTransfer)
        .where(PayoutTransfer.id == payout_transfer_id)
        .with_for_update()
    )
    if payout is None:
        raise PayoutReconciliationError("Payout transfer was not found.")

    if provider_transfer.reference != payout.transfer_reference:
        raise PayoutReconciliationError("Provider transfer reference does not match.")
    if provider_transfer.amount_minor != payout.amount_minor:
        raise PayoutReconciliationError("Provider transfer amount does not match.")
    if provider_transfer.currency_code.upper() != payout.currency_code.upper():
        raise PayoutReconciliationError("Provider transfer currency does not match.")

    provider_status = provider_transfer.status.strip().lower()
    if provider_status not in _PENDING_PROVIDER_STATUSES | {
        "success",
        "failed",
        "reversed",
    }:
        raise PayoutReconciliationError(
            f"Provider returned an unsupported transfer status: {provider_status or 'empty'}."
        )

    _reconcile_latest_attempt(
        db,
        payout=payout,
        provider_transfer=provider_transfer,
        provider_status=provider_status,
    )

    if provider_status in _PENDING_PROVIDER_STATUSES:
        if payout.status not in {
            PayoutTransferStatus.SUCCESSFUL,
            PayoutTransferStatus.FAILED,
            PayoutTransferStatus.REVERSED,
        }:
            payout.status = PayoutTransferStatus.PENDING
            payout.provider_transfer_code = (
                provider_transfer.provider_code or payout.provider_transfer_code
            )
            payout.failure_code = None
            payout.failure_message = None
        db.flush()
        return payout

    if provider_status == "success":
        try:
            return settle_successful_payout(
                db,
                payout_transfer_id=payout.id,
                provider_transfer_code=provider_transfer.provider_code,
            )
        except PayoutAccountingError as exc:
            raise PayoutReconciliationError(str(exc)) from exc

    if provider_status == "failed":
        try:
            return fail_reserved_payout(
                db,
                payout_transfer_id=payout.id,
                failure_code="provider_transfer_failed",
                failure_message="Paystack confirmed that the transfer failed.",
            )
        except PayoutAccountingError as exc:
            raise PayoutReconciliationError(str(exc)) from exc

    # Paystack's transfer.reversed event is a distinct post-settlement
    # accounting event. The ordinary transfer reference is not a reversal
    # reference. Do not fabricate one or automatically reverse the ledger.
    raise PayoutReconciliationError(
        "Provider reports a reversal; authoritative reversal evidence and "
        "the provider funding reconciliation must be reviewed before posting."
    )


def _reconcile_latest_attempt(
    db: Session,
    *,
    payout: PayoutTransfer,
    provider_transfer: ProviderTransfer,
    provider_status: str,
) -> None:
    attempt = db.scalar(
        select(PayoutAttempt)
        .where(PayoutAttempt.payout_transfer_id == payout.id)
        .order_by(PayoutAttempt.attempt_number.desc())
        .with_for_update()
    )
    if attempt is None or attempt.status not in {
        PayoutAttemptStatus.STARTED,
        PayoutAttemptStatus.UNKNOWN,
    }:
        return

    if provider_status == "failed":
        attempt.status = PayoutAttemptStatus.REJECTED
        attempt.error_code = "provider_transfer_failed"
        attempt.error_message = "Paystack confirmed that the transfer failed."
    else:
        # A verified transfer record proves the initiation was accepted,
        # even if the original HTTP response timed out.
        attempt.status = PayoutAttemptStatus.ACCEPTED
        attempt.provider_transfer_code = provider_transfer.provider_code
        attempt.response_metadata = {
            "reference": provider_transfer.reference,
            "transfer_code": provider_transfer.provider_code,
            "status": provider_status,
            "amount": provider_transfer.amount_minor,
            "currency": provider_transfer.currency_code,
        }
    attempt.finished_at = attempt.finished_at or datetime.now(timezone.utc)
    payout.provider_transfer_code = (
        provider_transfer.provider_code or payout.provider_transfer_code
    )
    db.flush()
