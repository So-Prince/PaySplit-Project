from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.payout_outbox import claim_outbox_events


DISPATCH_EVENT_TYPE = "payout.dispatch_requested"


def payout_dispatch_enabled(config=settings) -> bool:
    """Payout dispatch stays disabled until the Monnify adapter is accepted."""
    return False


def claim_payout_dispatch_batch(
    db: Session,
    *,
    limit: int = 20,
    stale_after_seconds: int = 300,
    max_attempts: int = 8,
    config=settings,
) -> list[int]:
    """
    Claim only payout-dispatch messages, and only while live payout gates pass.

    With the default configuration this returns an empty list without
    touching outbox rows. Provider I/O is intentionally not performed here.
    """
    if not payout_dispatch_enabled(config):
        return []

    return claim_outbox_events(
        db,
        limit=limit,
        stale_after_seconds=stale_after_seconds,
        max_attempts=max_attempts,
        event_types=(DISPATCH_EVENT_TYPE,),
    )


PROVIDER_EVENT_TYPE = "monnify.payout.provider_event_received"


def claim_payout_provider_event_batch(
    db: Session,
    *,
    limit: int = 20,
    stale_after_seconds: int = 300,
    max_attempts: int = 8,
    config=settings,
) -> list[int]:
    """Claim only Monnify disbursement notifications for read-only verification."""
    if config.payout_provider != "monnify":
        return []
    return claim_outbox_events(
        db,
        limit=limit,
        stale_after_seconds=stale_after_seconds,
        max_attempts=max_attempts,
        event_types=("monnify.payout.provider_event_received",),
    )
