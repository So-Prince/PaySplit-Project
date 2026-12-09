from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum as SQLAlchemyEnum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SplitExecutionType(str, Enum):
    AUTOMATIC = "automatic"
    MANUAL = "manual"


class SplitExecutionStatus(str, Enum):
    PENDING = "pending"
    SUCCESSFUL = "successful"
    PARTIALLY_COMPLETED = "partially_completed"
    FAILED = "failed"


class SplitAllocationStatus(str, Enum):
    ALLOCATED = "allocated"
    SKIPPED = "skipped"
    PENDING = "pending"
    FAILED = "failed"


class SplitExecution(Base):
    """
    One automatic or manual attempt to allocate salary funds.

    Amounts are stored in integer minor units:
        NGN 1.00 = 100 kobo.

    An execution is tied to one confirmed salary receipt and one
    user-owned salary account. Its historical amounts must not be
    recalculated from current split rules or destination records.
    """

    __tablename__ = "split_executions"

    __table_args__ = (
        ForeignKeyConstraint(
            ["salary_account_id", "user_id"],
            ["salary_accounts.id", "salary_accounts.user_id"],
            name="fk_split_executions_salary_account_owner",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "salary_receipt_transaction_id",
            "execution_type",
            name="uq_split_executions_receipt_type",
        ),
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_split_executions_user_idempotency",
        ),
        CheckConstraint(
            "length(currency_code) = 3",
            name="ck_split_executions_currency_length",
        ),
        CheckConstraint(
            "original_salary_minor > 0",
            name="ck_split_executions_original_salary_positive",
        ),
        CheckConstraint(
            "available_minor >= 0",
            name="ck_split_executions_available_nonnegative",
        ),
        CheckConstraint(
            "allocated_minor >= 0",
            name="ck_split_executions_allocated_nonnegative",
        ),
        CheckConstraint(
            "remaining_minor >= 0",
            name="ck_split_executions_remaining_nonnegative",
        ),
        CheckConstraint(
            "allocated_minor + remaining_minor = available_minor",
            name="ck_split_executions_amounts_reconcile",
        ),
        Index(
            "ix_split_executions_user_created",
            "user_id",
            "created_at",
        ),
        Index(
            "ix_split_executions_salary_receipt",
            "salary_receipt_transaction_id",
        ),
        Index(
            "ix_split_executions_status_created",
            "status",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey(
            "users.id",
            name="fk_split_executions_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    salary_account_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    salary_receipt_transaction_id: Mapped[int] = mapped_column(
        ForeignKey(
            "journal_transactions.id",
            name="fk_split_executions_salary_receipt",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    execution_type: Mapped[SplitExecutionType] = mapped_column(
        SQLAlchemyEnum(
            SplitExecutionType,
            name="split_execution_type",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    status: Mapped[SplitExecutionStatus] = mapped_column(
        SQLAlchemyEnum(
            SplitExecutionStatus,
            name="split_execution_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        default=SplitExecutionStatus.PENDING,
        nullable=False,
    )

    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    currency_code: Mapped[str] = mapped_column(
        String(3),
        default="NGN",
        nullable=False,
    )

    # Original confirmed salary receipt amount.
    original_salary_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    # Funds available to this particular execution.
    # For a manual execution, this excludes funds already allocated
    # by an earlier automatic execution.
    available_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    allocated_minor: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        nullable=False,
    )

    remaining_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    initiated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class SplitAllocation(Base):
    """
    Immutable historical record of one split rule's outcome.

    Rule and destination details are snapshots. They remain available
    even if the original rule or destination is later archived or
    deleted.

    A successful Wallet allocation references its posted journal
    transaction. A Beneficiary allocation must not be marked ALLOCATED
    unless a real payout has actually been completed and recorded.
    """

    __tablename__ = "split_allocations"

    __table_args__ = (
        UniqueConstraint(
            "split_execution_id",
            "split_rule_id",
            name="uq_split_allocations_execution_rule",
        ),
        CheckConstraint(
            "requested_minor >= 0",
            name="ck_split_allocations_requested_nonnegative",
        ),
        CheckConstraint(
            "available_minor >= 0",
            name="ck_split_allocations_available_nonnegative",
        ),
        CheckConstraint(
            "allocated_minor >= 0",
            name="ck_split_allocations_allocated_nonnegative",
        ),
        CheckConstraint(
            "length(destination_type) > 0",
            name="ck_split_allocations_destination_type",
        ),
        CheckConstraint(
            "priority_snapshot BETWEEN 1 AND 10",
            name="ck_split_allocations_priority_range",
        ),
        CheckConstraint(
            "allocation_type_snapshot IN ('fixed', 'percentage')",
            name="ck_split_allocations_allocation_type",
        ),
        Index(
            "ix_split_allocations_execution",
            "split_execution_id",
        ),
        Index(
            "ix_split_allocations_rule",
            "split_rule_id",
        ),
        Index(
            "ix_split_allocations_status",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    split_execution_id: Mapped[int] = mapped_column(
        ForeignKey(
            "split_executions.id",
            name="fk_split_allocations_execution",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    # Nullable so historical allocations survive deletion of a rule.
    # The rule's identifying details are preserved in snapshot fields.
    split_rule_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "split_rules.id",
            name="fk_split_allocations_rule",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    # Rule snapshots.
    rule_name_snapshot: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    allocation_type_snapshot: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    allocation_value_snapshot: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
    )

    priority_snapshot: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    # Destination snapshots.
    # destination_id is intentionally not a foreign key because
    # the destination may be either a Wallet or a Beneficiary.
    destination_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    destination_id_snapshot: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    destination_name_snapshot: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    destination_category_snapshot: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    requested_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    available_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    allocated_minor: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        nullable=False,
    )

    status: Mapped[SplitAllocationStatus] = mapped_column(
        SQLAlchemyEnum(
            SplitAllocationStatus,
            name="split_allocation_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    skip_reason: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )

    journal_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "journal_transactions.id",
            name="fk_split_allocations_journal_transaction",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
