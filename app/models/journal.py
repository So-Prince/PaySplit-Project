from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum as SQLAlchemyEnum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class JournalTransactionType(str, Enum):
    SALARY_RECEIPT = "salary_receipt"
    WALLET_ALLOCATION = "wallet_allocation"
    WALLET_TRANSFER = "wallet_transfer"
    BENEFICIARY_TRANSFER = "beneficiary_transfer"
    TRANSACTION_FEE = "transaction_fee"
    REVERSAL = "reversal"
    ADJUSTMENT = "adjustment"


class JournalTransactionStatus(str, Enum):
    PENDING = "pending"
    POSTED = "posted"
    FAILED = "failed"


class LedgerEntryDirection(str, Enum):
    DEBIT = "debit"
    CREDIT = "credit"


class JournalTransaction(Base):
    """
    Represents one auditable financial event.

    A transaction may contain multiple debit and credit entries.
    Only the posting service may transition a transaction to POSTED.

    Posted transactions must never be edited or deleted.
    Reversals are recorded as separate journal transactions.
    """

    __tablename__ = "journal_transactions"

    __table_args__ = (
        UniqueConstraint(
            "transaction_reference",
            name="uq_journal_transactions_reference",
        ),
        UniqueConstraint(
            "idempotency_scope",
            "idempotency_key",
            name="uq_journal_transactions_idempotency",
        ),
        UniqueConstraint(
            "source_system",
            "source_reference",
            name="uq_journal_transactions_source",
        ),
        UniqueConstraint(
            "reversal_of_id",
            name="uq_journal_transactions_reversal",
        ),
        CheckConstraint(
            "length(currency_code) = 3",
            name="ck_journal_transactions_currency_length",
        ),
        CheckConstraint(
            """
            (source_system IS NULL AND source_reference IS NULL)
            OR
            (source_system IS NOT NULL AND source_reference IS NOT NULL)
            """,
            name="ck_journal_transactions_source_pair",
        ),
        CheckConstraint(
            """
            reversal_of_id IS NULL
            OR transaction_type = 'reversal'
            """,
            name="ck_journal_transactions_reversal_type",
        ),
        CheckConstraint(
            """
            status != 'posted' OR posted_at IS NOT NULL
            """,
            name="ck_journal_transactions_posted_timestamp",
        ),
        Index(
            "ix_journal_transactions_user_created",
            "user_id",
            "created_at",
        ),
        Index(
            "ix_journal_transactions_status_created",
            "status",
            "created_at",
        ),
        Index(
            "ix_journal_transactions_type_created",
            "transaction_type",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    transaction_reference: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    transaction_type: Mapped[JournalTransactionType] = mapped_column(
        SQLAlchemyEnum(
            JournalTransactionType,
            name="journal_transaction_type",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    status: Mapped[JournalTransactionStatus] = mapped_column(
        SQLAlchemyEnum(
            JournalTransactionStatus,
            name="journal_transaction_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        default=JournalTransactionStatus.PENDING,
        nullable=False,
    )

    currency_code: Mapped[str] = mapped_column(
        String(3),
        default="NGN",
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Idempotency is scoped to prevent unrelated operations
    # from accidentally sharing the same key.
    idempotency_scope: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    # Optional reference to an external provider event.
    source_system: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    source_reference: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    # A reversal is a new transaction linked to the original.
    # UniqueConstraint allows at most one direct reversal per
    # original transaction in this initial design.
    reversal_of_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "journal_transactions.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )

    user_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )

    failure_code: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    failure_message: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    posted_at: Mapped[datetime | None] = mapped_column(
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


class LedgerEntry(Base):
    """
    Represents one debit or credit within a journal transaction.

    Amounts are stored in integer minor units.

    For NGN:
        100 kobo = NGN 1.00

    Entries are immutable after their parent transaction is posted.
    """

    __tablename__ = "ledger_entries"

    __table_args__ = (
        UniqueConstraint(
            "journal_transaction_id",
            "line_number",
            name="uq_ledger_entries_transaction_line",
        ),
        CheckConstraint(
            "amount_minor > 0",
            name="ck_ledger_entries_amount_positive",
        ),
        CheckConstraint(
            "line_number > 0",
            name="ck_ledger_entries_line_positive",
        ),
        CheckConstraint(
            "length(currency_code) = 3",
            name="ck_ledger_entries_currency_length",
        ),
        Index(
            "ix_ledger_entries_account_created",
            "ledger_account_id",
            "created_at",
        ),
        Index(
            "ix_ledger_entries_transaction",
            "journal_transaction_id",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    journal_transaction_id: Mapped[int] = mapped_column(
        ForeignKey(
            "journal_transactions.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    ledger_account_id: Mapped[int] = mapped_column(
        ForeignKey(
            "ledger_accounts.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    line_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    direction: Mapped[LedgerEntryDirection] = mapped_column(
        SQLAlchemyEnum(
            LedgerEntryDirection,
            name="ledger_entry_direction",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [
                item.value for item in enum
            ],
        ),
        nullable=False,
    )

    # Integer minor units: kobo for NGN.
    # BigInteger avoids the relatively small range of a
    # conventional 32-bit integer.
    amount_minor: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    currency_code: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
