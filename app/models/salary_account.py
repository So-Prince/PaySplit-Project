from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SQLAlchemyEnum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SalaryAccountStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    FAILED = "failed"
    CLOSED = "closed"


class SalarySettings(Base):
    """
    Salary preferences belonging to one PaySplit user.

    The expected salary day is informational. It never triggers
    a salary receipt or split execution.
    """

    __tablename__ = "salary_settings"

    __table_args__ = (
        CheckConstraint(
            "expected_salary_day IS NULL OR "
            "expected_salary_day BETWEEN 1 AND 31",
            name="ck_salary_settings_expected_day",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )

    expected_salary_day: Mapped[int | None] = mapped_column(
        Integer,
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


class SalaryAccount(Base):
    """
    A salary collection account issued by an external provider.

    PaySplit does not create bank account details itself.
    Account details must originate from a trusted provider integration.

    Account numbers are encrypted before database persistence.
    """

    __tablename__ = "salary_accounts"

    __table_args__ = (
        CheckConstraint(
            "status != 'active' OR ("
            "provider_name IS NOT NULL AND "
            "provider_account_reference IS NOT NULL AND "
            "bank_name IS NOT NULL AND "
            "account_name IS NOT NULL AND "
            "account_number_encrypted IS NOT NULL AND "
            "account_number_last4 IS NOT NULL AND "
            "provisioned_at IS NOT NULL"
            ")",
            name="ck_salary_account_active_has_details",
        ),
        UniqueConstraint(
            "id",
            "user_id",
            name="uq_salary_accounts_id_user_id",
        ),
        Index(
            "ix_salary_accounts_user_status",
            "user_id",
            "status",
        ),
        Index(
            "uq_salary_accounts_open_per_user",
            "user_id",
            unique=True,
            postgresql_where=text(
                "status IN ('pending', 'active')"
            ),
            sqlite_where=text(
                "status IN ('pending', 'active')"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    provider_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    provider_account_reference: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
        unique=True,
    )

    bank_name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    account_name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    account_number_encrypted: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    account_number_last4: Mapped[str | None] = mapped_column(
        String(4),
        nullable=True,
    )

    currency_code: Mapped[str] = mapped_column(
        String(3),
        default="NGN",
        nullable=False,
    )

    status: Mapped[SalaryAccountStatus] = mapped_column(
        SQLAlchemyEnum(
            SalaryAccountStatus,
            name="salary_account_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        default=SalaryAccountStatus.PENDING,
        nullable=False,
    )

    failure_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    provisioned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    closed_at: Mapped[datetime | None] = mapped_column(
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
