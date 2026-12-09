"""Generate period-based PaySplit PRD success metrics.

Example:
    python -m app.analytics.report --start-date 2026-12-01 --end-date 2026-12-31 --retention-day 30

No launch targets are embedded. The report emits observed numerators,
denominators and rates; it marks unavailable metrics rather than inventing data.
"""
import argparse
import json
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.models.payout import PayoutTransfer
from app.models.product_event import ProductEvent
from app.models.provider_funding_reconciliation import ProviderFundingStatementLine
from app.models.split_execution import SplitExecution, SplitExecutionStatus
from app.models.user import User


def _bounds(start_date: date, end_date: date):
    if end_date < start_date:
        raise ValueError("end-date must be on or after start-date.")
    start = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return start, end


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _rate(numerator: int, denominator: int):
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": round(numerator / denominator, 6) if denominator else None,
    }


def build_report(db, start_date: date, end_date: date, retention_day: int):
    start, end = _bounds(start_date, end_date)
    if retention_day < 1:
        raise ValueError("retention-day must be at least 1.")

    events = db.scalars(
        select(ProductEvent).where(
            ProductEvent.occurred_at >= start,
            ProductEvent.occurred_at < end,
        )
    ).all()
    by_name = {}
    for row in events:
        by_name.setdefault(row.event_name, []).append(row)

    users = db.scalars(
        select(User).where(User.created_at >= start, User.created_at < end)
    ).all()
    registered_ids = {user.id for user in users}
    verified_ids = {
        row.user_id for row in by_name.get("email_verified", [])
        if row.user_id is not None
    } & registered_ids

    signup_attempts = len(by_name.get("signup_attempt", []))
    signup_completions = len({
        row.user_id for row in by_name.get("signup_completed", [])
        if row.user_id is not None
    } & registered_ids)

    kyc_started_ids = {
        row.user_id for row in by_name.get("kyc_started", []) if row.user_id is not None
    }
    kyc_completed_ids = {
        row.user_id
        for row in db.scalars(
            select(ProductEvent).where(
                ProductEvent.event_name == "kyc_completed",
                ProductEvent.occurred_at < end,
            )
        ).all()
        if row.user_id is not None
    } & kyc_started_ids
    provisioned_ids = {
        row.user_id
        for row in db.scalars(
            select(ProductEvent).where(
                ProductEvent.event_name == "virtual_account_provisioned",
                ProductEvent.occurred_at < end,
            )
        ).all()
        if row.user_id is not None
    } & kyc_completed_ids

    def users_for(event_name):
        return {
            row.user_id for row in by_name.get(event_name, [])
            if row.user_id is not None
        } & registered_ids

    wallet_users = users_for("wallet_created")
    beneficiary_users = users_for("beneficiary_created")
    activated_rule_users = users_for("split_rule_activated")

    final_split_events = by_name.get("split_execution_outcome", [])
    successful_splits = sum(
        1 for row in final_split_events
        if (row.properties or {}).get("status") == SplitExecutionStatus.SUCCESSFUL.value
    )

    split_duplicate_groups = db.execute(
        select(
            SplitExecution.salary_receipt_transaction_id,
            SplitExecution.execution_type,
            func.count(SplitExecution.id),
        )
        .where(SplitExecution.created_at >= start, SplitExecution.created_at < end)
        .group_by(
            SplitExecution.salary_receipt_transaction_id,
            SplitExecution.execution_type,
        )
        .having(func.count(SplitExecution.id) > 1)
    ).all()
    duplicate_split_executions = sum(
        max(0, count - 1) for _, _, count in split_duplicate_groups
    )

    payout_duplicate_groups = db.execute(
        select(PayoutTransfer.split_allocation_id, func.count(PayoutTransfer.id))
        .where(PayoutTransfer.created_at >= start, PayoutTransfer.created_at < end)
        .group_by(PayoutTransfer.split_allocation_id)
        .having(func.count(PayoutTransfer.id) > 1)
    ).all()
    duplicate_payout_transfers = sum(
        max(0, count - 1) for _, count in payout_duplicate_groups
    )

    funding_status_rows = db.execute(
        select(
            ProviderFundingStatementLine.status,
            func.count(ProviderFundingStatementLine.id),
        )
        .where(
            ProviderFundingStatementLine.created_at >= start,
            ProviderFundingStatementLine.created_at < end,
        )
        .group_by(ProviderFundingStatementLine.status)
    ).all()
    funding_counts = {
        str(getattr(state, "value", state)): count
        for state, count in funding_status_rows
    }
    funding_resolved = sum(
        count for state, count in funding_counts.items() if state != "pending"
    )
    funding_matched = funding_counts.get("matched", 0)

    payout_counts = {}
    for row in by_name.get("external_transfer_outcome", []):
        outcome = (row.properties or {}).get("status")
        if outcome:
            payout_counts[outcome] = payout_counts.get(outcome, 0) + 1
    final_payouts = sum(
        payout_counts.get(state, 0)
        for state in ("successful", "failed", "reversed")
    )

    active_user_ids = {
        row.user_id for row in by_name.get("user_login", [])
        if row.user_id is not None
    }
    support_contacts = len(by_name.get("support_contact_received", []))

    # D-day retention: a user must log in during the UTC calendar day
    # exactly D days after registration. Only matured cohort users count.
    matured_users = [
        user for user in users
        if _aware(user.created_at) + timedelta(days=retention_day + 1) <= end
    ]
    retention_windows = {
        user.id: (
            _aware(user.created_at) + timedelta(days=retention_day),
            _aware(user.created_at) + timedelta(days=retention_day + 1),
        )
        for user in matured_users
    }
    retained_ids = set()
    if retention_windows:
        session_rows = db.scalars(
            select(ProductEvent).where(
                ProductEvent.event_name == "user_login",
                ProductEvent.user_id.in_(list(retention_windows)),
            )
        ).all()
        for row in session_rows:
            window = retention_windows.get(row.user_id)
            occurred_at = _aware(row.occurred_at)
            if window and window[0] <= occurred_at < window[1]:
                retained_ids.add(row.user_id)

    receipt_events = by_name.get("receipt_delivery_attempt", [])
    statement_events = by_name.get("statement_delivery_attempt", [])
    receipt_successes = sum(
        1 for row in receipt_events
        if (row.properties or {}).get("outcome") == "success"
    )
    statement_successes = sum(
        1 for row in statement_events
        if (row.properties or {}).get("outcome") == "success"
    )

    return {
        "period": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "timezone": "UTC",
        },
        "metrics": {
            "signup_completion_rate": _rate(signup_completions, signup_attempts),
            "email_verification_rate": _rate(len(verified_ids), len(users)),
            "kyc_completion_rate": _rate(len(kyc_completed_ids), len(kyc_started_ids)),
            "virtual_account_provisioning_rate": _rate(
                len(provisioned_ids), len(kyc_completed_ids)
            ),
            "wallet_creation_rate": _rate(len(wallet_users), len(users)),
            "beneficiary_setup_rate": _rate(len(beneficiary_users), len(users)),
            "split_rule_activation_rate": _rate(len(activated_rule_users), len(users)),
            "successful_split_execution_rate": _rate(
                successful_splits, len(final_split_events)
            ),
            "duplicate_execution_count": {
                "split_executions": duplicate_split_executions,
                "payout_transfers": duplicate_payout_transfers,
                "target": 0,
            },
            "transaction_reconciliation_rate": {
                "status": "partial_measurement",
                "scope": "provider_funding_statement_lines_only",
                **_rate(funding_matched, funding_resolved),
                "counts_by_status": funding_counts,
            },
            "transfer_failure_rate": _rate(
                payout_counts.get("failed", 0), final_payouts
            ),
            "receipt_availability": {
                "status": "successful_request_count_only",
                "successful_requests": receipt_successes,
            },
            "statement_availability": {
                "status": "successful_request_count_only",
                "successful_requests": statement_successes,
            },
            "active_user_retention": {
                "retention_day": retention_day,
                **_rate(len(retained_ids), len(matured_users)),
            },
            "support_contact_rate": {
                "support_contacts": support_contacts,
                "active_users": len(active_user_ids),
                "contacts_per_active_user": (
                    round(support_contacts / len(active_user_ids), 6)
                    if active_user_ids else None
                ),
                "status": "measured" if support_contacts else "no_contacts_recorded",
            },
        },
        "measurement_notes": [
            "No launch targets are embedded; agree targets after baselines and operating constraints are understood.",
            "KYC completion requires an approved provider result with provider name and reference.",
            "Virtual-account provisioning excludes the simulation provider.",
            "Transaction reconciliation currently measures provider-funding statement lines only; collection and payout statement reconciliation are not yet included.",
            "Receipt and statement counts reflect successful downloads; they do not prove availability for every eligible transaction.",
            "Transfer failure rate excludes pending and unknown transfers until a conclusive outcome exists.",
            "Retention is D-day retention based on successful login, not refresh-token rotation.",
            "Wallet, beneficiary and split-rule rates use users registered in the reporting period as their denominator.",
            "Support contacts are measurable only after the support system calls record_support_contact_event.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description="PaySplit PRD success metrics")
    parser.add_argument("--start-date", required=True, type=date.fromisoformat)
    parser.add_argument("--end-date", required=True, type=date.fromisoformat)
    parser.add_argument("--retention-day", required=True, type=int)
    args = parser.parse_args()

    db = SessionLocal()
    try:
        result = build_report(db, args.start_date, args.end_date, args.retention_day)
        print(json.dumps(result, indent=2, default=str))
    finally:
        db.close()


if __name__ == "__main__":
    main()
