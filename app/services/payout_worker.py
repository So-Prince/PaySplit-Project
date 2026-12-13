from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.payout_outbox import claim_outbox_events


DISPATCH_EVENT_TYPE = "payout.dispatch_requested"


def payout_dispatch_enabled(config=settings) -> bool:
    """Permit only explicitly enabled Monnify Sandbox dispatch; never live money movement."""
    return bool(
        getattr(config, "payout_sandbox_dispatch_enabled", False)
        and getattr(config, "payout_provider", "disabled") == "monnify"
        and getattr(config, "monnify_env", "sandbox") == "sandbox"
        and getattr(config, "monnify_base_url", "") == "https://sandbox.monnify.com"
        and getattr(config, "app_env", "development").lower() not in {"production", "prod", "demo"}
        and not getattr(config, "payout_live_enabled", True)
        and not getattr(config, "payout_funding_confirmed", True)
        and bool(getattr(config, "monnify_disbursement_account_number", None))
    )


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
