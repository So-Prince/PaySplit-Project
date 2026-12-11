from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.payout_outbox import claim_outbox_events


DISPATCH_EVENT_TYPE = "payout.dispatch_requested"


def payout_dispatch_enabled(config=settings) -> bool:
    """
    Return True only when all existing live payout gates are explicitly met.

    This is a worker safety check in addition to configuration validation.
    It deliberately does not infer funding readiness from a reserved ledger
    balance or from the existence of a Paystack API key.
    """
    provider_ready = (
        config.payout_provider == "paystack"
        and config.paystack_secret_key is not None
        and config.paystack_webhook_secret is not None
    ) or (
        config.payout_provider == "hepaid"
        and config.hepaid_secret_key is not None
        and config.hepaid_webhook_secret is not None
    )
    return bool(
        provider_ready
        and config.payout_live_enabled
        and config.payout_funding_confirmed
        and (
            config.payout_provider != "hepaid"
            or config.hepaid_balance_held_settlement_confirmed
        )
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


PROVIDER_EVENT_TYPE = "payout.provider_event_received"


def claim_payout_provider_event_batch(
    db: Session,
    *,
    limit: int = 20,
    stale_after_seconds: int = 300,
    max_attempts: int = 8,
    config=settings,
) -> list[int]:
    """
    Claim provider webhook events for read-only verification/reconciliation.

    Unlike transfer dispatch, reconciliation does not require the live
    dispatch/funding flags. It requires only the Paystack adapter to be
    configured so an already-received event can be verified safely.
    """
    configured = (
        config.payout_provider == "hepaid" and config.hepaid_secret_key is not None
    ) or (
        config.payout_provider == "paystack" and config.paystack_secret_key is not None
    )
    if not configured:
        return []

    return claim_outbox_events(
        db,
        limit=limit,
        stale_after_seconds=stale_after_seconds,
        max_attempts=max_attempts,
        event_types=(PROVIDER_EVENT_TYPE,),
    )
