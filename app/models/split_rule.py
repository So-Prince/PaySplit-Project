from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SQLAlchemyEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AllocationType(str, Enum):
    FIXED = "fixed"
    PERCENTAGE = "percentage"


class SplitRuleStatus(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"


class SplitRule(Base):
    __tablename__ = "split_rules"

    __table_args__ = (
        CheckConstraint(
            """
            (
                wallet_id IS NOT NULL
                AND beneficiary_id IS NULL
            )
            OR
            (
                wallet_id IS NULL
                AND beneficiary_id IS NOT NULL
            )
            """,
            name="ck_split_rule_exactly_one_destination",
        ),
        CheckConstraint(
            "allocation_value > 0",
            name="ck_split_rule_allocation_value_positive",
        ),
        CheckConstraint(
            "priority >= 1 AND priority <= 10",
            name="ck_split_rule_priority_range",
        ),
        CheckConstraint(
        "allocation_type != 'percentage' OR allocation_value <= 100",
        name="ck_split_rule_percentage_maximum",
        ),
        Index(
            "ix_split_rules_user_status",
            "user_id",
            "status",
            "archived_at",
        ),
        Index(
            "ix_split_rules_user_priority_created",
            "user_id",
            "priority",
            "created_at",
        ),
        Index(
            "uq_split_rules_wallet_active_record",
            "wallet_id",
            unique=True,
            postgresql_where=text(
            "wallet_id IS NOT NULL AND archived_at IS NULL"
            ),
            sqlite_where=text(
            "wallet_id IS NOT NULL AND archived_at IS NULL"
            ),
        ),
        Index(
            "uq_split_rules_beneficiary_active_record",
            "beneficiary_id",
            unique=True,
            postgresql_where=text(
            "beneficiary_id IS NOT NULL AND archived_at IS NULL"
            ),
            sqlite_where=text(
            "beneficiary_id IS NOT NULL AND archived_at IS NULL"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        index=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    wallet_id: Mapped[int | None] = mapped_column(
        ForeignKey("wallets.id", ondelete="RESTRICT"),
        nullable=True,
    )

    beneficiary_id: Mapped[int | None] = mapped_column(
        ForeignKey("beneficiaries.id", ondelete="RESTRICT"),
        nullable=True,
    )

    allocation_type: Mapped[AllocationType] = mapped_column(
        SQLAlchemyEnum(
            AllocationType,
            name="split_rule_allocation_type",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    # Four decimal places support both fixed amounts and percentages.
    # API validation limits fixed amounts to two decimal places.
    allocation_value: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
    )

    priority: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    status: Mapped[SplitRuleStatus] = mapped_column(
        SQLAlchemyEnum(
            SplitRuleStatus,
            name="split_rule_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        default=SplitRuleStatus.DRAFT,
        nullable=False,
    )

    archived_at: Mapped[datetime | None] = mapped_column(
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