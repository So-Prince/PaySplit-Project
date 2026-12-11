from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SQLAlchemyEnum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class LedgerAccountScope(str, Enum):
    USER = "user"
    PLATFORM = "platform"


class LedgerAccountType(str, Enum):
    CUSTOMER_SALARY = "customer_salary"
    CUSTOMER_WALLET = "customer_wallet"

    SETTLEMENT_CASH = "settlement_cash"
    PROVIDER_CLEARING = "provider_clearing"
    BENEFICIARY_PAYABLE = "beneficiary_payable"
    PLATFORM_FEE_REVENUE = "platform_fee_revenue"
    PROVIDER_FEE_EXPENSE = "provider_fee_expense"
    SUSPENSE = "suspense"


class LedgerNormalBalance(str, Enum):
    DEBIT = "debit"
    CREDIT = "credit"


class LedgerAccountStatus(str, Enum):
    ACTIVE = "active"
    CLOSED = "closed"


class LedgerAccount(Base):
    """
    Chart-of-accounts and subledger account registry.

    This model does not store balances.

    User accounts map to a specific salary account or Wallet.
    Platform accounts represent accounting control accounts.

    Actual financial balances will be derived from posted
    double-entry ledger entries.
    """

    __tablename__ = "ledger_accounts"

    __table_args__ = (
        UniqueConstraint(
            "account_code",
            name="uq_ledger_accounts_account_code",
        ),
        UniqueConstraint(
            "wallet_id",
            name="uq_ledger_accounts_wallet",
        ),
        UniqueConstraint(
            "salary_account_id",
            name="uq_ledger_accounts_salary_account",
        ),
        ForeignKeyConstraint(
            ["wallet_id", "user_id"],
            ["wallets.id", "wallets.user_id"],
            name="fk_ledger_accounts_wallet_owner",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["salary_account_id", "user_id"],
            ["salary_accounts.id", "salary_accounts.user_id"],
            name="fk_ledger_accounts_salary_owner",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "length(currency_code) = 3",
            name="ck_ledger_accounts_currency_length",
        ),
        CheckConstraint(
            """
            (
                scope = 'user'
                AND user_id IS NOT NULL
            )
            OR
            (
                scope = 'platform'
                AND user_id IS NULL
            )
            """,
            name="ck_ledger_accounts_scope_owner",
        ),
        CheckConstraint(
            """
            (
                account_type = 'customer_salary'
                AND scope = 'user'
                AND salary_account_id IS NOT NULL
                AND wallet_id IS NULL
            )
            OR
            (
                account_type = 'customer_wallet'
                AND scope = 'user'
                AND wallet_id IS NOT NULL
                AND salary_account_id IS NULL
            )
            OR
            (
                account_type NOT IN (
                    'customer_salary',
                    'customer_wallet'
                )
                AND scope = 'platform'
                AND wallet_id IS NULL
                AND salary_account_id IS NULL
            )
            """,
            name="ck_ledger_accounts_type_mapping",
        ),
        Index(
            "ix_ledger_accounts_user_currency",
            "user_id",
            "currency_code",
        ),
        Index(
            "ix_ledger_accounts_type_status",
            "account_type",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    account_code: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    scope: Mapped[LedgerAccountScope] = mapped_column(
        SQLAlchemyEnum(
            LedgerAccountScope,
            name="ledger_account_scope",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    account_type: Mapped[LedgerAccountType] = mapped_column(
        SQLAlchemyEnum(
            LedgerAccountType,
            name="ledger_account_type",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    normal_balance: Mapped[LedgerNormalBalance] = mapped_column(
        SQLAlchemyEnum(
            LedgerNormalBalance,
            name="ledger_normal_balance",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    currency_code: Mapped[str] = mapped_column(
        String(3),
        default="NGN",
        nullable=False,
    )

    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    wallet_id: Mapped[int | None] = mapped_column(
        ForeignKey("wallets.id", ondelete="RESTRICT"),
        nullable=True,
    )

    salary_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("salary_accounts.id", ondelete="RESTRICT"),
        nullable=True,
    )

    status: Mapped[LedgerAccountStatus] = mapped_column(
        SQLAlchemyEnum(
            LedgerAccountStatus,
            name="ledger_account_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        default=LedgerAccountStatus.ACTIVE,
        nullable=False,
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