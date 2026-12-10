from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.encryption import decrypt_value
from app.models.destinations import Beneficiary
from app.models.payout import (
    OutboxEvent,
    OutboxEventStatus,
    PayoutAttempt,
    PayoutAttemptStatus,
    PayoutTransfer,
    PayoutTransferStatus,
)
from app.services.payout_attempts import (
    PayoutAttemptError,
    record_payout_attempt_accepted,
    record_payout_attempt_rejected,
    record_payout_attempt_unknown,
    start_payout_attempt,
)
from app.services.payout_outbox import complete_outbox_event
from app.services.payout_providers import PayoutProvider, PayoutProviderError
from app.services.payout_worker import claim_payout_dispatch_batch


DISPATCH_EVENT_TYPE = "payout.dispatch_requested"


class PayoutDispatchWorkerError(Exception):
    """Raised when a claimed payout-dispatch message is invalid."""


def process_payout_dispatch_outbox_item(
    db: Session,
    *,
    outbox_event_id: int,
    provider: PayoutProvider,
) -> str:
    """
    Initiate one reserved payout after persisting a STARTED attempt.

    The provider POST is never made inside a database transaction. A process
    crash after the attempt is committed leaves a STARTED attempt; recovery
    converts it to UNKNOWN and does not issue another transfer request.
    Provider acceptance is PENDING, never financial settlement.
    """
    outbox = db.scalar(
        select(OutboxEvent)
        .where(OutboxEvent.id == outbox_event_id)
        .with_for_update()
    )
    if outbox is None or outbox.status != OutboxEventStatus.PROCESSING:
        raise PayoutDispatchWorkerError(
            "A claimed payout-dispatch outbox row is required."
        )
    if outbox.event_type != DISPATCH_EVENT_TYPE:
        raise PayoutDispatchWorkerError(
            "Outbox row is not a payout-dispatch request."
        )

    try:
        payout_id = int((outbox.payload or {}).get("payout_transfer_id"))
    except (TypeError, ValueError):
        raise PayoutDispatchWorkerError(
            "Payout-dispatch payload has no valid payout identifier."
        )

    payout = db.scalar(
        select(PayoutTransfer)
        .where(PayoutTransfer.id == payout_id)
        .with_for_update()
    )
    if payout is None or payout.provider != provider.name:
        raise PayoutDispatchWorkerError(
            "The payout instruction or configured provider was not found."
        )

    if payout.status in {
        PayoutTransferStatus.PENDING,
        PayoutTransferStatus.SUCCESSFUL,
        PayoutTransferStatus.FAILED,
        PayoutTransferStatus.REVERSED,
        PayoutTransferStatus.UNKNOWN,
    }:
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "already_handled"

    if payout.status not in {
        PayoutTransferStatus.CREATED, PayoutTransferStatus.QUEUED,
        PayoutTransferStatus.PROCESSING,
    }:
        raise PayoutDispatchWorkerError("Payout is not eligible for dispatch.")

    bank_code = account_number = account_name = None
    if provider.name == "hepaid":
        beneficiary = db.scalar(
            select(Beneficiary)
            .where(
                Beneficiary.id == payout.beneficiary_id,
                Beneficiary.user_id == payout.user_id,
                Beneficiary.archived_at.is_(None),
            )
            .with_for_update()
        )
        if (
            beneficiary is None
            or beneficiary.payout_provider != "hepaid"
            or beneficiary.account_validation_status != "verified"
            or beneficiary.account_verified_at is None
            or beneficiary.provider_recipient_status != "not_required"
            or beneficiary.provider_recipient_code is not None
            or beneficiary.bank_code != payout.bank_code_snapshot
            or beneficiary.account_name != payout.account_name_snapshot
            or beneficiary.account_number_last4 != payout.account_number_last4_snapshot
        ):
            raise PayoutDispatchWorkerError(
                "HePaid beneficiary verification no longer matches the reserved payout snapshot."
            )
        try:
            account_number = decrypt_value(beneficiary.account_number_encrypted)
        except Exception as exc:
            raise PayoutDispatchWorkerError(
                "HePaid beneficiary account number could not be decrypted."
            ) from exc
        if (
            len(account_number) != 10 or not account_number.isdigit()
            or account_number[-4:] != payout.account_number_last4_snapshot
        ):
            raise PayoutDispatchWorkerError(
                "HePaid beneficiary account number does not match the reserved snapshot."
            )
        bank_code = beneficiary.bank_code
        account_name = beneficiary.account_name
    elif not payout.provider_recipient_code:
        raise PayoutDispatchWorkerError(
            "Paystack payout is not eligible for dispatch or has no provisioned recipient."
        )

    existing_attempt = db.scalar(
        select(PayoutAttempt)
        .where(
            PayoutAttempt.payout_transfer_id == payout.id,
            PayoutAttempt.status.in_(
                [PayoutAttemptStatus.STARTED, PayoutAttemptStatus.UNKNOWN]
            ),
        )
        .order_by(PayoutAttempt.attempt_number.desc())
        .with_for_update()
    )
    if existing_attempt is not None:
        if existing_attempt.status == PayoutAttemptStatus.STARTED:
            # A prior worker may have crashed after the POST reached Paystack.
            # Never repeat the POST: preserve the reservation and reconcile.
            record_payout_attempt_unknown(
                db,
                attempt_id=existing_attempt.id,
                error_code="dispatch_worker_interrupted",
                error_message=(
                    "Dispatch worker stopped after recording the attempt; "
                    "provider outcome must be reconciled before retry."
                ),
            )
        complete_outbox_event(db, event_id=outbox.id)
        db.commit()
        return "needs_reconciliation"

    attempt = start_payout_attempt(db, payout_transfer_id=payout.id)
    attempt_id = attempt.id
    # Capture the immutable instruction snapshot before committing the
    # attempt; the provider request must use exactly the reserved values.
    amount_minor = payout.amount_minor
    recipient_code = payout.provider_recipient_code
    transfer_reference = payout.transfer_reference
    currency_code = payout.currency_code
    reason = payout.narration_snapshot or "PaySplit beneficiary payout"
    attempt_idempotency_key = attempt.idempotency_key

    # Persist STARTED before any provider network request.
    db.commit()

    try:
        if provider.name == "hepaid":
            transfer = provider.initiate_transfer(
                amount_minor=amount_minor,
                reference=transfer_reference,
                reason=reason,
                currency_code=currency_code,
                bank_code=bank_code,
                account_number=account_number,
                account_name=account_name,
                idempotency_key=attempt_idempotency_key,
            )
        else:
            transfer = provider.initiate_transfer(
                amount_minor=amount_minor,
                recipient_code=recipient_code,
                reference=transfer_reference,
                reason=reason,
                currency_code=currency_code,
            )
    except PayoutProviderError as exc:
        if exc.code == "provider_outcome_unknown":
            record_payout_attempt_unknown(
                db,
                attempt_id=attempt_id,
                error_code=exc.code,
                error_message=str(exc),
            )
            outcome = "needs_reconciliation"
        else:
            record_payout_attempt_rejected(
                db,
                attempt_id=attempt_id,
                error_code=exc.code,
                error_message=str(exc),
            )
            outcome = "rejected"
    except Exception:
        # Unexpected transport/runtime errors after the POST boundary are
        # ambiguous. Do not release funds or automatically retry the POST.
        record_payout_attempt_unknown(
            db,
            attempt_id=attempt_id,
            error_code="dispatch_unexpected_error",
            error_message=(
                "Unexpected provider dispatch error; reconcile by the "
                "existing transfer reference before retry."
            ),
        )
        outcome = "needs_reconciliation"
    else:
        if (
            transfer.reference != transfer_reference
            or transfer.amount_minor != amount_minor
            or transfer.currency_code.upper() != currency_code.upper()
        ):
            record_payout_attempt_unknown(
                db,
                attempt_id=attempt_id,
                error_code="provider_response_mismatch",
                error_message=(
                    "Provider initiation response did not match the reserved "
                    "reference, amount, and currency."
                ),
                response_metadata={
                    "reference": transfer.reference,
                    "status": transfer.status,
                    "amount": transfer.amount_minor,
                    "currency": transfer.currency_code,
                    "fee": transfer.fee_minor,
                },
            )
            outcome = "needs_reconciliation"
        else:
            record_payout_attempt_accepted(
                db,
                attempt_id=attempt_id,
                provider_transfer_code=transfer.provider_code,
                response_metadata={
                    "reference": transfer.reference,
                    "transfer_code": transfer.provider_code,
                    "status": transfer.status,
                    "amount": transfer.amount_minor,
                    "currency": transfer.currency_code,
                    "fee": transfer.fee_minor,
                },
                provider_fee_minor=transfer.fee_minor,
            )
            outcome = "accepted"

    complete_outbox_event(db, event_id=outbox_event_id)
    db.commit()
    return outcome


def run_payout_dispatch_batch(
    db: Session,
    *,
    provider: PayoutProvider,
    limit: int = 20,
    stale_after_seconds: int = 300,
    max_attempts: int = 8,
    config=None,
) -> dict[str, int]:
    """
    Claim and process a bounded dispatch batch, subject to all live gates.

    The live gates include explicit funding confirmation. This runner must
    remain disabled until the merchant funding, fees, clearing and settlement
    model has been validated operationally.
    """
    from app.core.config import settings

    active_config = config or settings
    claimed_ids = claim_payout_dispatch_batch(
        db,
        limit=limit,
        stale_after_seconds=stale_after_seconds,
        max_attempts=max_attempts,
        config=active_config,
    )
    db.commit()

    counts = {
        "claimed": len(claimed_ids),
        "accepted": 0,
        "rejected": 0,
        "needs_reconciliation": 0,
        "already_handled": 0,
        "failed": 0,
    }

    for outbox_event_id in claimed_ids:
        try:
            outcome = process_payout_dispatch_outbox_item(
                db,
                outbox_event_id=outbox_event_id,
                provider=provider,
            )
        except PayoutDispatchWorkerError as exc:
            db.rollback()
            event = db.scalar(
                select(OutboxEvent)
                .where(OutboxEvent.id == outbox_event_id)
                .with_for_update()
            )
            if event is not None and event.status == OutboxEventStatus.PROCESSING:
                event.last_error = str(exc)[:2000]
                event.status = OutboxEventStatus.FAILED
                event.locked_at = None
                db.commit()
            counts["failed"] += 1
        except PayoutAttemptError:
            # If the attempt transition failed, do not blindly retry a
            # provider POST. Leave the claimed row for lease recovery and
            # operator inspection.
            db.rollback()
            counts["failed"] += 1
        else:
            counts[outcome] += 1

    return counts
