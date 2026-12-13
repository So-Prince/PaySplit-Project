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
    "processing",
    "otp",
    "pending_authorization",
    "otp_email_dispatch_failed",
    "otp_delivery_failed",
    "awaiting_processing",
    "in_progress",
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
    Apply a transfer status obtained from the configured provider's authenticated verify API.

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
        "succeeded",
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

    if provider_status == "reversed":
        if payout.provider != "monnify":
            raise PayoutReconciliationError(
                "reversal evidence is only supported for Monnify transfers."
            )
        if not provider_transfer.provider_code:
            raise PayoutReconciliationError(
                "Provider reversal response has no authoritative transfer identifier."
            )
        # The provider reversal response returns the transfer amount but
        # retains the fee. If the reversal event arrives before the success
        # event, first book the verified payout and its fee, then reverse only
        # the amount. This preserves the retained fee as an expense.
        try:
            from app.services.payout_accounting import reverse_successful_payout
            if payout.status == PayoutTransferStatus.SUCCESSFUL and payout.provider_fee_minor != provider_transfer.fee_minor:
                raise PayoutReconciliationError("Provider reversal fee does not match the settled payout fee.")
            if payout.status == PayoutTransferStatus.REVERSED:
                return reverse_successful_payout(
                    db,
                    payout_transfer_id=payout.id,
                    provider_reversal_reference=provider_transfer.provider_code,
                )
            if payout.status != PayoutTransferStatus.SUCCESSFUL:
                settle_successful_payout(
                    db,
                    payout_transfer_id=payout.id,
                    provider_transfer_code=provider_transfer.provider_code,
                    provider_fee_minor=provider_transfer.fee_minor,
                    defer_execution_refresh=True,
                )
            return reverse_successful_payout(
                db,
                payout_transfer_id=payout.id,
                provider_reversal_reference=provider_transfer.provider_code,
            )
        except PayoutAccountingError as exc:
            raise PayoutReconciliationError(str(exc)) from exc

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

    if provider_status in {"success", "succeeded"}:
        try:
            return settle_successful_payout(
                db,
                payout_transfer_id=payout.id,
                provider_transfer_code=provider_transfer.provider_code,
                provider_fee_minor=provider_transfer.fee_minor,
            )
        except PayoutAccountingError as exc:
            raise PayoutReconciliationError(str(exc)) from exc

    if provider_status == "failed":
        try:
            return fail_reserved_payout(
                db,
                payout_transfer_id=payout.id,
                failure_code="provider_transfer_failed",
                failure_message=f"{payout.provider.title()} confirmed that the transfer failed.",
            )
        except PayoutAccountingError as exc:
            raise PayoutReconciliationError(str(exc)) from exc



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
        attempt.error_message = f"{payout.provider.title()} confirmed that the transfer failed."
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
            "fee": provider_transfer.fee_minor,
        }
    attempt.finished_at = attempt.finished_at or datetime.now(timezone.utc)
    payout.provider_transfer_code = (
        provider_transfer.provider_code or payout.provider_transfer_code
    )
    db.flush()
