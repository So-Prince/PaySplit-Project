import argparse
import calendar
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.journal import (
    JournalTransaction,
    JournalTransactionStatus,
    JournalTransactionType,
    LedgerEntry,
    LedgerEntryDirection,
)
from app.models.ledger import LedgerAccount, LedgerAccountType
from app.models.payout import PayoutTransfer, PayoutTransferStatus
from app.models.notification import Notification
from app.models.split_execution import SplitExecution
from app.models.user import User
from app.services.notifications import create_notification

logger = logging.getLogger("paysplit.workers.monthly_summaries")


def _month_window(year: int, month: int) -> tuple[datetime, datetime]:
    if not 2000 <= year <= 2200 or not 1 <= month <= 12:
        raise ValueError("A valid summary year and month are required.")
    start = datetime(year, month, 1, tzinfo=timezone.utc)
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(year, month + 1, 1, tzinfo=timezone.utc)
    return start, end


def generate_monthly_split_summaries(
    db: Session,
    *,
    year: int,
    month: int,
) -> dict[str, int]:
    """Queue one idempotent summary per verified user and currency.

    Salary totals are taken from posted salary-receipt ledger credits.
    Allocation totals come from persisted split execution results, and
    disbursement totals include only payouts whose current state is successful.
    """
    start, end = _month_window(year, month)
    salary_rows = db.execute(
        select(
            JournalTransaction.user_id,
            JournalTransaction.currency_code,
            func.sum(LedgerEntry.amount_minor),
            func.count(func.distinct(JournalTransaction.id)),
        )
        .join(
            LedgerEntry,
            LedgerEntry.journal_transaction_id == JournalTransaction.id,
        )
        .join(
            LedgerAccount,
            LedgerAccount.id == LedgerEntry.ledger_account_id,
        )
        .join(User, User.id == JournalTransaction.user_id)
        .where(
            JournalTransaction.transaction_type == JournalTransactionType.SALARY_RECEIPT,
            JournalTransaction.status == JournalTransactionStatus.POSTED,
            JournalTransaction.posted_at >= start,
            JournalTransaction.posted_at < end,
            LedgerEntry.direction == LedgerEntryDirection.CREDIT,
            LedgerAccount.account_type == LedgerAccountType.CUSTOMER_SALARY,
            LedgerAccount.user_id == JournalTransaction.user_id,
            User.is_active.is_(True),
            User.is_email_verified.is_(True),
        )
        .group_by(JournalTransaction.user_id, JournalTransaction.currency_code)
    ).all()

    created = 0
    skipped_existing = 0
    period_label = f"{calendar.month_name[month]} {year}"

    for user_id, currency_code, salary_total, salary_count in salary_rows:
        allocated_total = int(db.scalar(
            select(func.coalesce(func.sum(SplitExecution.allocated_minor), 0)).where(
                SplitExecution.user_id == user_id,
                SplitExecution.currency_code == currency_code,
                SplitExecution.created_at >= start,
                SplitExecution.created_at < end,
            )
        ) or 0)
        split_count = int(db.scalar(
            select(func.count(SplitExecution.id)).where(
                SplitExecution.user_id == user_id,
                SplitExecution.currency_code == currency_code,
                SplitExecution.created_at >= start,
                SplitExecution.created_at < end,
            )
        ) or 0)
        successful_disbursements = int(db.scalar(
            select(func.coalesce(func.sum(PayoutTransfer.amount_minor), 0)).where(
                PayoutTransfer.user_id == user_id,
                PayoutTransfer.currency_code == currency_code,
                PayoutTransfer.status == PayoutTransferStatus.SUCCESSFUL,
                PayoutTransfer.confirmed_at >= start,
                PayoutTransfer.confirmed_at < end,
            )
        ) or 0)

        deduplication_key = (
            f"monthly_split_summary:{year:04d}-{month:02d}:{currency_code}"
        )
        already_processed = db.scalar(
            select(Notification.id).where(
                Notification.user_id == user_id,
                Notification.deduplication_key == deduplication_key,
            )
        ) is not None
        # create_notification owns deduplication through the unique
        # (user_id, deduplication_key) constraint.
        notification = create_notification(
            db,
            user_id=user_id,
            notification_type="monthly_split_summary",
            title=f"Your PaySplit summary for {period_label}",
            body=(
                f"You received {currency_code} {int(salary_total or 0) / 100:,.2f} "
                f"across {int(salary_count or 0)} salary payment(s). "
                f"{currency_code} {allocated_total / 100:,.2f} was successfully allocated."
            ),
            deduplication_key=deduplication_key,
            data={
                "period_label": period_label,
                "currency_code": currency_code,
                "salary_received_minor": int(salary_total or 0),
                "salary_payment_count": int(salary_count or 0),
                "allocated_minor": allocated_total,
                "successful_disbursements_minor": successful_disbursements,
                "split_count": split_count,
            },
        )
        # The email outbox event is committed atomically with the first
        # notification. Re-running the worker does not enqueue a duplicate.
        created += 0 if already_processed else 1
        skipped_existing += 1 if already_processed else 0

    db.flush()
    return {
        "eligible_user_currencies": len(salary_rows),
        "notifications_created": created,
        "already_processed": skipped_existing,
    }


def _previous_month(now: datetime) -> tuple[int, int]:
    if now.month == 1:
        return now.year - 1, 12
    return now.year, now.month - 1



def run_previous_month_summary_once(
    *,
    session_factory=SessionLocal,
    now: datetime | None = None,
) -> dict[str, int]:
    """Generate the previous UTC month's summary under a PostgreSQL transaction lock.

    The API process calls this periodically, avoiding a separately billed cron
    service. A transaction-scoped advisory lock prevents multiple web instances
    from running the monthly batch concurrently. The notification deduplication
    key makes retries after restarts safe.
    """
    db = session_factory()
    try:
        if db.get_bind().dialect.name != "postgresql":
            logger.info("Monthly summary scheduler skipped: PostgreSQL is required for its distributed lock.")
            return {"skipped": 1}
        lock_acquired = db.execute(
            text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
            {"lock_key": 7429012401},
        ).scalar()
        if not lock_acquired:
            db.rollback()
            return {"skipped": 1}
        year, month = _previous_month(now or datetime.now(timezone.utc))
        result = generate_monthly_split_summaries(db, year=year, month=month)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Queue idempotent monthly PaySplit summaries."
    )
    parser.add_argument("--month", help="Month to summarize in YYYY-MM format; defaults to previous UTC month.")
    args = parser.parse_args()
    if args.month:
        try:
            year_text, month_text = args.month.split("-", 1)
            year, month = int(year_text), int(month_text)
            _month_window(year, month)
        except (ValueError, TypeError) as exc:
            raise SystemExit("--month must be a valid YYYY-MM value.") from exc
    else:
        year, month = _previous_month(datetime.now(timezone.utc))

    db = SessionLocal()
    try:
        result = generate_monthly_split_summaries(db, year=year, month=month)
        db.commit()
        logger.info("Monthly PaySplit summaries queued: %s", result)
    except Exception:
        db.rollback()
        logger.exception("Monthly PaySplit summary generation failed.")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
