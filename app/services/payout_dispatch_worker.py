"""Idempotent Monnify Sandbox payout dispatch with durable attempt tracking."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.encryption import decrypt_value
from app.models.destinations import Beneficiary
from app.models.payout import OutboxEvent, OutboxEventStatus, PayoutTransfer, PayoutTransferStatus
from app.services.payout_attempts import record_payout_attempt_unknown, start_payout_attempt
from app.services.payout_accounting import fail_reserved_payout
from app.services.payout_outbox import claim_outbox_events, complete_outbox_event, retry_outbox_event
from app.services.payout_providers import PayoutProvider, PayoutProviderError, get_payout_provider
from app.services.payout_reconciliation import PayoutReconciliationError, apply_verified_transfer
from app.services.payout_worker import payout_dispatch_enabled

DISPATCH_EVENT_TYPE = "payout.dispatch_requested"


class PayoutDispatchWorkerError(Exception):
    """Raised when a payout dispatch message cannot be processed safely."""


def _empty_counts(claimed: int = 0) -> dict[str, int]:
    return {"claimed": claimed, "accepted": 0, "rejected": 0,
            "needs_reconciliation": 0, "already_handled": 0, "failed": 0}


def _fail_local_preflight(db: Session, *, payout: PayoutTransfer, outbox: OutboxEvent, code: str, message: str) -> str:
    fail_reserved_payout(
        db,
        payout_transfer_id=payout.id,
        failure_code=code,
        failure_message=message,
    )
    complete_outbox_event(db, event_id=outbox.id)
    db.commit()
    return "rejected"


def process_payout_dispatch_outbox_item(
    db: Session, *, outbox_event_id: int, provider: PayoutProvider, config=settings,
) -> str:
    if not payout_dispatch_enabled(config):
        raise PayoutDispatchWorkerError("Monnify payout dispatch is disabled by Sandbox configuration.")
    outbox = db.scalar(select(OutboxEvent).where(OutboxEvent.id == outbox_event_id).with_for_update())
    if outbox is None or outbox.status != OutboxEventStatus.PROCESSING:
        raise PayoutDispatchWorkerError("A claimed payout-dispatch outbox row is required.")
    if outbox.event_type != DISPATCH_EVENT_TYPE:
        raise PayoutDispatchWorkerError("Outbox row is not a payout-dispatch request.")

    payout_id = (outbox.payload or {}).get("payout_transfer_id")
    if not isinstance(payout_id, int):
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "failed"
    payout = db.scalar(select(PayoutTransfer).where(PayoutTransfer.id == payout_id).with_for_update())
    if payout is None:
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "failed"
    if payout.provider != provider.name:
        return _fail_local_preflight(
            db, payout=payout, outbox=outbox,
            code="payout_provider_mismatch",
            message="Configured payout provider does not match the reserved payout.",
        )
    if payout.status not in {PayoutTransferStatus.CREATED, PayoutTransferStatus.QUEUED}:
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "already_handled"

    beneficiary = db.scalar(select(Beneficiary).where(
        Beneficiary.id == payout.beneficiary_id,
        Beneficiary.user_id == payout.user_id,
        Beneficiary.archived_at.is_(None),
    ))
    if (beneficiary is None or beneficiary.account_validation_status != "verified"
            or beneficiary.account_verified_at is None or beneficiary.payout_provider != "monnify"
            or not beneficiary.bank_code or not beneficiary.account_name
            or beneficiary.name != payout.beneficiary_name_snapshot
            or beneficiary.account_name != payout.account_name_snapshot
            or beneficiary.bank_name != payout.bank_name_snapshot
            or beneficiary.bank_code != payout.bank_code_snapshot
            or beneficiary.account_number_last4 != payout.account_number_last4_snapshot):
        return _fail_local_preflight(
            db, payout=payout, outbox=outbox,
            code="beneficiary_snapshot_mismatch",
            message="Beneficiary details changed or are no longer verified; no transfer was sent.",
        )
    try:
        account_number = decrypt_value(beneficiary.account_number_encrypted)
    except Exception as exc:
        return _fail_local_preflight(
            db, payout=payout, outbox=outbox,
            code="beneficiary_decryption_failed",
            message="Beneficiary account could not be safely decrypted; no transfer was sent.",
        )
    if len(account_number) != 10 or not account_number.isdigit():
        return _fail_local_preflight(
            db, payout=payout, outbox=outbox,
            code="beneficiary_account_invalid",
            message="Beneficiary account number is invalid; no transfer was sent.",
        )

    snapshot = {
        "payout_id": payout.id, "amount_minor": payout.amount_minor,
        "currency_code": payout.currency_code, "reference": payout.transfer_reference,
        "account_number": account_number, "account_name": beneficiary.account_name,
        "bank_code": beneficiary.bank_code,
        "narration": payout.narration_snapshot or "PaySplit beneficiary payout",
    }
    db.commit()  # Release locks before provider I/O.

    try:
        available = provider.get_balance_minor(currency_code="NGN")
        if available < snapshot["amount_minor"]:
            retry_outbox_event(db, event_id=outbox_event_id,
                               error="Monnify disbursement wallet has insufficient available balance.",
                               retryable=True)
            db.commit()
            return "needs_reconciliation"
    except PayoutProviderError as exc:
        retry_outbox_event(db, event_id=outbox_event_id,
                           error=f"Monnify wallet balance check failed: {exc.code}",
                           retryable=exc.retryable)
        db.commit()
        return "needs_reconciliation"

    attempt = start_payout_attempt(db, payout_transfer_id=snapshot["payout_id"])
    attempt_id = attempt.id
    db.commit()  # Persist STARTED before the transfer POST.

    try:
        initiated = provider.initiate_transfer(
            amount_minor=snapshot["amount_minor"], recipient_code="",
            reference=snapshot["reference"], reason=snapshot["narration"],
            currency_code=snapshot["currency_code"], account_number=snapshot["account_number"],
            account_name=snapshot["account_name"], bank_code=snapshot["bank_code"],
        )
    except PayoutProviderError as exc:
        # A failed HTTP call does not prove no transfer was created. Never
        # retry the POST; reconcile this immutable reference first.
        record_payout_attempt_unknown(
            db, attempt_id=attempt_id, error_code=exc.code or "provider_outcome_unknown",
            error_message="Monnify transfer outcome requires status reconciliation.",
        )
        complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "needs_reconciliation"

    try:
        reconciled = apply_verified_transfer(db, payout_transfer_id=snapshot["payout_id"],
                                             provider_transfer=initiated)
    except PayoutReconciliationError:
        db.rollback()
        record_payout_attempt_unknown(
            db, attempt_id=attempt_id, error_code="provider_response_mismatch",
            error_message="Monnify initiation response requires status reconciliation.",
        )
        complete_outbox_event(db, event_id=outbox_event_id)
        db.commit()
        return "needs_reconciliation"

    complete_outbox_event(db, event_id=outbox_event_id)
    db.commit()
    return "rejected" if reconciled.status == PayoutTransferStatus.FAILED else "accepted"


def run_payout_dispatch_batch(
    db: Session, *, provider: PayoutProvider | None = None, limit: int = 20,
    stale_after_seconds: int = 300, max_attempts: int = 8, config=settings,
) -> dict[str, int]:
    if not payout_dispatch_enabled(config):
        return _empty_counts()
    if not 1 <= limit <= 100:
        raise ValueError("Payout dispatch batch size must be between 1 and 100.")
    owns_provider = provider is None
    active_provider = provider or get_payout_provider()
    try:
        claimed = claim_outbox_events(
            db, limit=limit, stale_after_seconds=stale_after_seconds,
            max_attempts=max_attempts, event_types=(DISPATCH_EVENT_TYPE,),
        )
        db.commit()
        counts = _empty_counts(len(claimed))
        for event_id in claimed:
            try:
                outcome = process_payout_dispatch_outbox_item(
                    db, outbox_event_id=event_id, provider=active_provider, config=config,
                )
                key = {"accepted": "accepted", "rejected": "rejected",
                       "needs_reconciliation": "needs_reconciliation",
                       "already_handled": "already_handled"}.get(outcome, "failed")
                counts[key] += 1
            except Exception:
                db.rollback()
                counts["needs_reconciliation"] += 1
                try:
                    retry_outbox_event(
                        db, event_id=event_id,
                        error="Payout dispatch interrupted; reconcile provider reference.",
                        retryable=False, max_attempts=max_attempts,
                    )
                    db.commit()
                except Exception:
                    db.rollback()
        return counts
    finally:
        if owns_provider:
            close = getattr(active_provider, "close", None)
            if close:
                close()
