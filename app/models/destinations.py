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
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class WalletCategory(str, Enum):
    SAVINGS = "savings"
    EMERGENCY = "emergency"
    RENT = "rent"
    BILLS = "bills"
    EDUCATION = "education"
    TRAVEL = "travel"
    INVESTMENT = "investment"
    OTHER = "other"


class BeneficiaryCategory(str, Enum):
    FAMILY = "family"
    PERSONAL = "personal"
    RENT = "rent"
    UTILITIES = "utilities"
    EDUCATION = "education"
    BILLS = "bills"
    OTHER = "other"


class Wallet(Base):
    """
    A user's internal salary-allocation destination.

    No independent balance is stored here.
    Wallet balances will be derived from ledger entries
    when the ledger module is implemented.
    """

    __tablename__ = "wallets"

    __table_args__ = (
        CheckConstraint(
            "target_amount IS NULL OR target_amount > 0",
            name="ck_wallet_target_amount_positive",
        ),
        UniqueConstraint(
            "id",
            "user_id",
            name="uq_wallets_id_user_id",
        ),
        Index(
            "ix_wallets_user_archived",
            "user_id",
            "archived_at",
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

    category: Mapped[WalletCategory] = mapped_column(
        SQLAlchemyEnum(
            WalletCategory,
            name="wallet_category",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    target_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2),
        nullable=True,
    )

    # PaySplit's initial launch market is Nigeria.
    currency_code: Mapped[str] = mapped_column(
        String(3),
        default="NGN",
        nullable=False,
    )

    # Soft deletion preserves the destination record.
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


class Beneficiary(Base):
    """
    An external recipient saved by a PaySplit user.

    Account numbers are encrypted before persistence.
    Only the last four digits are stored separately
    for ordinary masked API responses.
    """

    __tablename__ = "beneficiaries"

    __table_args__ = (
        Index(
            "ix_beneficiaries_user_archived",
            "user_id",
            "archived_at",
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
        String(150),
        nullable=False,
    )

    category: Mapped[BeneficiaryCategory] = mapped_column(
        SQLAlchemyEnum(
            BeneficiaryCategory,
            name="beneficiary_category",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    bank_name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    # Bank routing code and provider recipient reference are operational
    # metadata, not substitutes for verifying the encrypted account number.
    bank_code: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    payout_provider: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    provider_recipient_code: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    # Recipient provisioning is separate from bank-account verification.
    # "unknown" blocks blind retries after an ambiguous provider response.
    provider_recipient_status: Mapped[str] = mapped_column(
        String(30),
        default="not_created",
        nullable=False,
    )

    provider_recipient_attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    account_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    account_number_encrypted: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    account_number_last4: Mapped[str] = mapped_column(
        String(4),
        nullable=False,
    )

    account_name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    narration: Mapped[str | None] = mapped_column(
        String(140),
        nullable=True,
    )

    # No banking/payment provider has been integrated yet.
    # Therefore, account details must not be represented
    # as provider-verified.
    account_validation_status: Mapped[str] = mapped_column(
        String(30),
        default="not_integrated",
        nullable=False,
    )

    account_name_source: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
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
