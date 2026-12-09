import argparse
import logging
import signal
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.services.payout_dispatch_worker import run_payout_dispatch_batch
from app.services.payout_provider_event_worker import run_payout_provider_event_batch
from app.services.payout_providers import PayoutProvider, get_payout_provider


logger = logging.getLogger("paysplit.workers.payouts")


def _zero_dispatch_counts() -> dict[str, int]:
    return {
        "claimed": 0,
        "accepted": 0,
        "rejected": 0,
        "needs_reconciliation": 0,
        "already_handled": 0,
        "failed": 0,
    }


def _zero_provider_event_counts() -> dict[str, int]:
    return {
        "claimed": 0,
        "processed": 0,
        "needs_review": 0,
        "retry_scheduled": 0,
        "failed": 0,
    }


def validate_worker_configuration(config=settings) -> None:
    """Fail closed unless the read-only Paystack verification adapter is configured."""
    if config.payout_provider != "paystack":
        raise RuntimeError(
            "Payout worker requires PAYOUT_PROVIDER=paystack. "
            "No outbox events were claimed."
        )
    if config.paystack_secret_key is None:
        raise RuntimeError(
            "Payout worker requires PAYSTACK_SECRET_KEY to verify provider transfers. "
            "No outbox events were claimed."
        )


def run_payout_worker_once(
    *,
    provider: PayoutProvider | None = None,
    config=settings,
    session_factory: Callable[[], Session] = SessionLocal,
    batch_size: int = 20,
) -> dict[str, dict[str, int]]:
    """
    Run one bounded provider-event reconciliation and payout-dispatch cycle.

    Provider-event reconciliation is read-only at the provider boundary and
    may run while live dispatch is disabled. Dispatch remains independently
    protected by PAYOUT_LIVE_ENABLED and PAYOUT_FUNDING_CONFIRMED inside the
    dispatch service. Each pipeline receives a fresh DB session.
    """
    if batch_size < 1 or batch_size > 100:
        raise ValueError("Worker batch size must be between 1 and 100.")

    validate_worker_configuration(config)

    owns_provider = provider is None
    active_provider = provider or get_payout_provider()
    try:
        event_db = session_factory()
        try:
            provider_events = run_payout_provider_event_batch(
                event_db,
                provider=active_provider,
                limit=batch_size,
                config=config,
            )
        except Exception:
            event_db.rollback()
            raise
        finally:
            event_db.close()

        dispatch_db = session_factory()
        try:
            dispatch = run_payout_dispatch_batch(
                dispatch_db,
                provider=active_provider,
                limit=batch_size,
                config=config,
            )
        except Exception:
            dispatch_db.rollback()
            raise
        finally:
            dispatch_db.close()

        return {
            "provider_events": provider_events,
            "dispatch": dispatch,
        }
    finally:
        if owns_provider:
            close = getattr(active_provider, "close", None)
            if close is not None:
                close()


def _log_cycle(result: dict[str, dict[str, int]]) -> None:
    logger.info(
        "Payout worker cycle completed | provider_events=%s | dispatch=%s",
        result["provider_events"],
        result["dispatch"],
    )


def run_payout_worker(
    *,
    once: bool = False,
    poll_interval_seconds: int = 5,
    batch_size: int = 20,
    config=settings,
) -> None:
    if poll_interval_seconds < 1:
        raise ValueError("Poll interval must be at least one second.")
    if batch_size < 1 or batch_size > 100:
        raise ValueError("Worker batch size must be between 1 and 100.")

    validate_worker_configuration(config)
    stop_requested = False

    def request_stop(signum: int, frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True
        logger.info("Received shutdown signal %s; finishing current cycle.", signum)

    previous_sigint = signal.signal(signal.SIGINT, request_stop)
    previous_sigterm = signal.signal(signal.SIGTERM, request_stop)
    try:
        while not stop_requested:
            try:
                result = run_payout_worker_once(
                    config=config,
                    batch_size=batch_size,
                )
                _log_cycle(result)
            except Exception:
                logger.exception("Payout worker cycle failed.")

            if once or stop_requested:
                break
            time.sleep(poll_interval_seconds)
    finally:
        signal.signal(signal.SIGINT, previous_sigint)
        signal.signal(signal.SIGTERM, previous_sigterm)


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Process PaySplit Paystack payout outbox events. "
            "Transfer dispatch remains subject to the explicit live-funding gates."
        )
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one bounded cycle and exit.",
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=5,
        help="Seconds between cycles in continuous mode (default: 5).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=20,
        help="Maximum events per pipeline per cycle (1-100; default: 20).",
    )
    return parser


def main() -> None:
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    args = build_argument_parser().parse_args()
    run_payout_worker(
        once=args.once,
        poll_interval_seconds=args.poll_interval,
        batch_size=args.batch_size,
    )


if __name__ == "__main__":
    main()
