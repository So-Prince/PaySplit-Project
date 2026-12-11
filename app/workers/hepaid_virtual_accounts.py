"""Reconcile pending HePaid salary virtual accounts using read-only lookups."""
import argparse
import logging
import signal
import time

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.salary_provisioning import (
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from app.services.salary_provisioning import reconcile_hepaid_salary_provisioning_request

logger = logging.getLogger("paysplit.workers.hepaid_virtual_accounts")


def run_once(*, batch_size: int = 20) -> dict[str, int]:
    if not 1 <= batch_size <= 100:
        raise ValueError("Batch size must be between 1 and 100.")
    if not settings.hepaid_balance_held_settlement_confirmed:
        raise RuntimeError(
            "HePaid balance-held settlement is not confirmed; no accounts were reconciled."
        )
    db = SessionLocal()
    try:
        request_ids = list(db.scalars(
            select(SalaryProvisioningRequest.id)
            .where(
                SalaryProvisioningRequest.provider_name == "hepaid",
                SalaryProvisioningRequest.status == SalaryProvisioningStatus.PENDING,
                SalaryProvisioningRequest.requires_reconciliation.is_(True),
                SalaryProvisioningRequest.provider_request_reference.is_not(None),
            )
            .order_by(SalaryProvisioningRequest.requested_at)
            .limit(batch_size)
        ))
    finally:
        db.close()

    counts = {"checked": 0, "active": 0, "failed": 0, "pending": 0, "errors": 0}
    for request_id in request_ids:
        item_db = SessionLocal()
        try:
            result = reconcile_hepaid_salary_provisioning_request(
                item_db, request_id=request_id
            )
            counts["checked"] += 1
            if result.status == SalaryProvisioningStatus.SUCCEEDED:
                counts["active"] += 1
            elif result.status == SalaryProvisioningStatus.FAILED:
                counts["failed"] += 1
            else:
                counts["pending"] += 1
        except Exception:
            item_db.rollback()
            logger.exception("HePaid virtual-account reconciliation failed for request %s.", request_id)
            counts["errors"] += 1
        finally:
            item_db.close()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-interval", type=int, default=60)
    parser.add_argument("--batch-size", type=int, default=20)
    args = parser.parse_args()
    if args.poll_interval < 1:
        parser.error("--poll-interval must be at least one second.")

    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    stop = False

    def request_stop(signum, frame):
        nonlocal stop
        stop = True

    old_int = signal.signal(signal.SIGINT, request_stop)
    old_term = signal.signal(signal.SIGTERM, request_stop)
    try:
        while not stop:
            result = run_once(batch_size=args.batch_size)
            logger.info("HePaid virtual-account reconciliation: %s", result)
            if args.once or stop:
                break
            time.sleep(args.poll_interval)
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)


if __name__ == "__main__":
    main()
