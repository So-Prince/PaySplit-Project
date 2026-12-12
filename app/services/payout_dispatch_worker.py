"""Payout dispatch is intentionally disabled during the Monnify migration.

Ledger reservations and reconciliation primitives remain available for
historical records and tests. No provider transfer request may be sent until
the Monnify disbursement adapter and its acceptance suite are complete.
"""
from sqlalchemy.orm import Session

from app.services.payout_providers import PayoutProvider, PayoutProviderError


class PayoutDispatchWorkerError(Exception):
    """Raised when payout dispatch is not enabled."""


def process_payout_dispatch_outbox_item(
    db: Session,
    *,
    outbox_event_id: int,
    provider: PayoutProvider,
) -> str:
    raise PayoutDispatchWorkerError(
        "Monnify payout dispatch is disabled pending adapter and reconciliation acceptance."
    )


def run_payout_dispatch_batch(
    db: Session,
    *,
    provider: PayoutProvider | None = None,
    limit: int = 20,
    stale_after_seconds: int = 300,
    max_attempts: int = 8,
    config=None,
) -> dict[str, int]:
    # Do not claim outbox rows while no accepted provider adapter is enabled.
    # This prevents a worker from stranding reserved funds or sending a real
    # transfer through an incomplete integration.
    return {
        "claimed": 0,
        "accepted": 0,
        "rejected": 0,
        "needs_reconciliation": 0,
        "already_handled": 0,
        "failed": 0,
    }
