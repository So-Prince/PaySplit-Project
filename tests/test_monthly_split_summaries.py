from datetime import datetime, timezone

from sqlalchemy import select

from app.models.journal import JournalTransaction
from app.models.notification import Notification
from app.models.payout import OutboxEvent
from app.models.split_execution import SplitExecution
from app.services.email_outbox import NOTIFICATION_EMAIL_EVENT
from app.workers.monthly_split_summaries import generate_monthly_split_summaries
from tests.conftest import TestingSessionLocal
from tests.test_incoming_payments import make_event, make_owner, process


def test_monthly_summary_uses_posted_salary_and_split_records_once(client):
    db = TestingSessionLocal()
    try:
        user, salary_account = make_owner(db)
        receipt, _ = process(db, make_event(
            event_ref="monthly-summary-event",
            payment_ref="monthly-summary-payment",
        ))
        transaction = db.get(JournalTransaction, receipt.journal_transaction_id)
        transaction.posted_at = datetime(2026, 11, 15, tzinfo=timezone.utc)
        execution = db.scalar(select(SplitExecution).where(
            SplitExecution.salary_receipt_transaction_id == transaction.id
        ))
        execution.created_at = datetime(2026, 11, 15, tzinfo=timezone.utc)
        db.commit()

        first = generate_monthly_split_summaries(db, year=2026, month=11)
        db.commit()
        assert first == {
            "eligible_user_currencies": 1,
            "notifications_created": 1,
            "already_processed": 0,
        }

        notification = db.scalar(select(Notification).where(
            Notification.user_id == transaction.user_id,
            Notification.notification_type == "monthly_split_summary",
        ))
        assert notification is not None
        assert notification.data["salary_received_minor"] == 25_000_000
        assert notification.data["currency_code"] == "NGN"
        assert notification.data["split_count"] == 1
        email_event = db.scalar(select(OutboxEvent).where(
            OutboxEvent.event_type == NOTIFICATION_EMAIL_EVENT,
            OutboxEvent.aggregate_id == f"user:{transaction.user_id}",
            OutboxEvent.payload["template"].as_string() == "monthly_split_summary",
        ))
        assert email_event is not None
        assert email_event.payload["template"] == "monthly_split_summary"

        second = generate_monthly_split_summaries(db, year=2026, month=11)
        db.commit()
        assert second == {
            "eligible_user_currencies": 1,
            "notifications_created": 0,
            "already_processed": 1,
        }
        assert db.query(Notification).filter(
            Notification.user_id == transaction.user_id,
            Notification.notification_type == "monthly_split_summary",
        ).count() == 1
    finally:
        db.close()


def test_month_window_validates_year_and_month():
    import pytest
    from app.workers.monthly_split_summaries import _month_window

    with pytest.raises(ValueError):
        _month_window(2026, 13)


def test_in_process_scheduler_skips_non_postgresql_test_database():
    from app.workers.monthly_split_summaries import run_previous_month_summary_once

    assert run_previous_month_summary_once(session_factory=TestingSessionLocal) == {"skipped": 1}
