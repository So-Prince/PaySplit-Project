"""PRD-linked integration regressions for split allocation invariants.

These tests exercise the real automatic salary-receipt split path, rather than
only testing the integer/percentage helper functions in isolation.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from app.models.destinations import Wallet, WalletCategory
from app.models.split_execution import (
    SplitAllocation,
    SplitAllocationStatus,
    SplitExecution,
    SplitExecutionStatus,
)
from app.models.split_rule import AllocationType, SplitRule, SplitRuleStatus
from tests.conftest import TestingSessionLocal
from tests.test_incoming_payments import make_event, make_owner, process


def _add_wallet_rule(
    db,
    *,
    user_id: int,
    name: str,
    amount: str,
    priority: int,
    allocation_type: AllocationType = AllocationType.FIXED,
    created_at: datetime | None = None,
):
    wallet = Wallet(
        user_id=user_id,
        name=f"{name} wallet",
        category=WalletCategory.SAVINGS,
        currency_code="NGN",
    )
    db.add(wallet)
    db.flush()

    rule = SplitRule(
        user_id=user_id,
        name=name,
        wallet_id=wallet.id,
        allocation_type=allocation_type,
        allocation_value=Decimal(amount),
        priority=priority,
        status=SplitRuleStatus.ACTIVE,
    )
    if created_at is not None:
        rule.created_at = created_at
    db.add(rule)
    db.flush()
    return wallet, rule


def _process_salary_with_rules(db):
    event = make_event(
        event_ref=f"split-matrix-event-{datetime.now(timezone.utc).timestamp()}",
        payment_ref=f"split-matrix-payment-{datetime.now(timezone.utc).timestamp()}",
    )
    record, created = process(db, event)
    assert created is True
    assert record.journal_transaction_id is not None

    execution = db.scalar(
        select(SplitExecution).where(
            SplitExecution.salary_receipt_transaction_id
            == record.journal_transaction_id
        )
    )
    assert execution is not None

    allocations = db.scalars(
        select(SplitAllocation)
        .where(SplitAllocation.split_execution_id == execution.id)
        .order_by(SplitAllocation.id.asc())
    ).all()
    return execution, allocations


def test_split_priority_and_equal_priority_creation_order_are_deterministic(client):
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)

        _, earliest = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Earliest high-priority rule",
            amount="200000.00",
            priority=1,
            created_at=base_time,
        )
        _, later_same_priority = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Later high-priority rule",
            amount="100000.00",
            priority=1,
            created_at=base_time + timedelta(seconds=1),
        )
        _, lower_priority = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Lower-priority rule",
            amount="10000.00",
            priority=2,
            created_at=base_time - timedelta(seconds=1),
        )
        db.commit()

        execution, allocations = _process_salary_with_rules(db)

        assert [item.split_rule_id for item in allocations] == [
            earliest.id,
            later_same_priority.id,
            lower_priority.id,
        ]
        assert [item.status for item in allocations] == [
            SplitAllocationStatus.ALLOCATED,
            SplitAllocationStatus.SKIPPED,
            SplitAllocationStatus.ALLOCATED,
        ]
        assert allocations[1].skip_reason == "insufficient_available_funds"
        assert execution.allocated_minor == 21_000_000
        assert execution.remaining_minor == 4_000_000
        assert execution.allocated_minor + execution.remaining_minor == (
            execution.available_minor
        )
        assert execution.status == SplitExecutionStatus.PARTIALLY_COMPLETED
    finally:
        db.close()


def test_percentage_rules_use_original_salary_not_decreasing_remainder(client):
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        _, ten_percent = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Ten percent",
            amount="10",
            priority=1,
            allocation_type=AllocationType.PERCENTAGE,
        )
        _, twenty_percent = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Twenty percent",
            amount="20",
            priority=2,
            allocation_type=AllocationType.PERCENTAGE,
        )
        db.commit()

        execution, allocations = _process_salary_with_rules(db)

        assert [item.split_rule_id for item in allocations] == [
            ten_percent.id,
            twenty_percent.id,
        ]
        assert [item.requested_minor for item in allocations] == [
            2_500_000,
            5_000_000,
        ]
        assert execution.original_salary_minor == 25_000_000
        assert execution.allocated_minor == 7_500_000
        assert execution.remaining_minor == 17_500_000
    finally:
        db.close()


def test_insufficient_fixed_rule_is_skipped_and_later_rules_still_run(client):
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        _, too_large = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Unaffordable fixed allocation",
            amount="300000.00",
            priority=1,
        )
        _, affordable_one = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Affordable allocation one",
            amount="50000.00",
            priority=2,
        )
        _, affordable_two = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Affordable allocation two",
            amount="20000.00",
            priority=3,
        )
        db.commit()

        execution, allocations = _process_salary_with_rules(db)

        assert [item.split_rule_id for item in allocations] == [
            too_large.id,
            affordable_one.id,
            affordable_two.id,
        ]
        assert allocations[0].status == SplitAllocationStatus.SKIPPED
        assert allocations[0].skip_reason == "insufficient_available_funds"
        assert allocations[0].allocated_minor == 0
        assert allocations[1].status == SplitAllocationStatus.ALLOCATED
        assert allocations[2].status == SplitAllocationStatus.ALLOCATED
        assert execution.allocated_minor == 7_000_000
        assert execution.remaining_minor == 18_000_000
        assert execution.allocated_minor <= execution.available_minor
    finally:
        db.close()


def test_allocation_history_preserves_rule_and_destination_snapshots(client):
    db = TestingSessionLocal()
    try:
        user, _ = make_owner(db)
        wallet, rule = _add_wallet_rule(
            db,
            user_id=user.id,
            name="Original rule name",
            amount="1000.00",
            priority=1,
        )
        db.commit()

        execution, allocations = _process_salary_with_rules(db)
        assert len(allocations) == 1
        allocation_id = allocations[0].id
        wallet_id = wallet.id
        rule_id = rule.id

        wallet.name = "Renamed wallet"
        rule.name = "Renamed rule"
        wallet.archived_at = datetime.now(timezone.utc)
        rule.status = SplitRuleStatus.PAUSED
        db.commit()

        snapshot = db.get(SplitAllocation, allocation_id)
        assert snapshot is not None
        assert snapshot.split_rule_id == rule_id
        assert snapshot.rule_name_snapshot == "Original rule name"
        assert snapshot.destination_id_snapshot == wallet_id
        assert snapshot.destination_name_snapshot == "Original rule name wallet"
        assert snapshot.requested_minor == 100_000
        assert snapshot.allocated_minor == 100_000
        assert snapshot.status == SplitAllocationStatus.ALLOCATED
        assert execution.allocated_minor == 100_000
    finally:
        db.close()
