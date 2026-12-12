"""One-shot reconciliation worker for uncertain Monnify reserved accounts."""
import argparse
import json
import logging

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.salary_provisioning import (
    SalaryProvisioningRequest,
    SalaryProvisioningStatus,
)
from app.services.salary_provisioning import reconcile_monnify_salary_provisioning_request

logger = logging.getLogger("paysplit.workers.monnify_salary_reconciliation")


def run_monnify_salary_reconciliation_once(*, session_factory=SessionLocal, limit: int = 20):
    if not 1 <= limit <= 100:
        raise ValueError("Reconciliation batch size must be between 1 and 100.")
    if settings.salary_account_provider != "monnify":
        return {"examined": 0, "reconciled": 0, "still_pending": 0, "failed": 0}

    db = session_factory()
    try:
        request_ids = db.scalars(
            select(SalaryProvisioningRequest.id)
            .where(
                SalaryProvisioningRequest.provider_name == "monnify",
                SalaryProvisioningRequest.status == SalaryProvisioningStatus.PENDING,
                SalaryProvisioningRequest.requires_reconciliation.is_(True),
                SalaryProvisioningRequest.provider_request_reference.is_not(None),
            )
            .order_by(SalaryProvisioningRequest.requested_at.asc())
            .limit(limit)
        ).all()
    finally:
        db.close()

    counts = {
        "examined": len(request_ids),
        "reconciled": 0,
        "still_pending": 0,
        "failed": 0,
    }
    for request_id in request_ids:
        item_db = session_factory()
        try:
            result = reconcile_monnify_salary_provisioning_request(
                item_db,
                request_id=request_id,
            )
            if (
                result.status == SalaryProvisioningStatus.SUCCEEDED
                and not result.requires_reconciliation
            ):
                counts["reconciled"] += 1
            else:
                counts["still_pending"] += 1
        except Exception:
            item_db.rollback()
            logger.exception("Monnify salary-account reconciliation failed for request_id=%s", request_id)
            counts["failed"] += 1
        finally:
            item_db.close()
    return counts


def main():
    parser = argparse.ArgumentParser(
        description="Reconcile uncertain Monnify Sandbox reserved-account requests"
    )
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    result = run_monnify_salary_reconciliation_once(limit=args.limit)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
