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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ProviderFundingReconciliationStatus(str, Enum):
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"


class ProviderFundingStatementLineStatus(str, Enum):
    MATCHED = "matched"
    PENDING = "pending"
    UNMATCHED = "unmatched"
    MISMATCH = "mismatch"
    DUPLICATE = "duplicate"


class ProviderFundingStatement(Base):
    """Idempotent record of one imported provider statement for funding movements."""

    __tablename__ = "provider_funding_statements"

    __table_args__ = (
        UniqueConstraint(
            "provider",
            "statement_reference",
            name="uq_provider_funding_statements_provider_reference",
        ),
        CheckConstraint(
            "length(currency_code) = 3",
            name="ck_provider_funding_statements_currency_length",
        ),
        CheckConstraint("line_count >= 0", name="ck_provider_funding_statements_line_count"),
        CheckConstraint("matched_count >= 0", name="ck_provider_funding_statements_matched_count"),
        CheckConstraint("pending_count >= 0", name="ck_provider_funding_statements_pending_count"),
        CheckConstraint("unmatched_count >= 0", name="ck_provider_funding_statements_unmatched_count"),
        CheckConstraint("mismatch_count >= 0", name="ck_provider_funding_statements_mismatch_count"),
        CheckConstraint("duplicate_count >= 0", name="ck_provider_funding_statements_duplicate_count"),
        Index("ix_provider_funding_statements_provider_created", "provider", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    statement_reference: Mapped[str] = mapped_column(String(150), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    matched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pending_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unmatched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mismatch_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[ProviderFundingReconciliationStatus] = mapped_column(
        SQLAlchemyEnum(
            ProviderFundingReconciliationStatus,
            name="provider_funding_reconciliation_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class ProviderFundingStatementLine(Base):
    """PII-minimised statement line and its deterministic reconciliation result."""

    __tablename__ = "provider_funding_statement_lines"

    __table_args__ = (
        UniqueConstraint(
            "statement_id",
            "provider_entry_reference",
            name="uq_provider_funding_statement_lines_entry",
        ),
        CheckConstraint("amount_minor > 0", name="ck_provider_funding_statement_line_amount"),
        CheckConstraint("direction IN ('debit', 'credit')", name="ck_provider_funding_statement_line_direction"),
        CheckConstraint("settlement_status IN ('pending', 'settled')", name="ck_provider_funding_statement_line_settlement_status"),
        CheckConstraint(
            "length(currency_code) = 3",
            name="ck_provider_funding_statement_line_currency",
        ),
        Index(
            "ix_provider_funding_statement_lines_provider_reference",
            "provider",
            "provider_entry_reference",
        ),
        Index(
            "ix_provider_funding_statement_lines_status",
            "status",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    statement_id: Mapped[int] = mapped_column(
        ForeignKey("provider_funding_statements.id", name="fk_provider_funding_statement_lines_statement", ondelete="RESTRICT"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_entry_reference: Mapped[str] = mapped_column(String(150), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    settlement_status: Mapped[str] = mapped_column(String(20), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    funding_transfer_id: Mapped[int | None] = mapped_column(
        ForeignKey("provider_funding_transfers.id", name="fk_provider_funding_statement_lines_transfer", ondelete="RESTRICT"),
        nullable=True,
    )
    status: Mapped[ProviderFundingStatementLineStatus] = mapped_column(
        SQLAlchemyEnum(
            ProviderFundingStatementLineStatus,
            name="provider_funding_statement_line_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        nullable=False,
    )
    discrepancy_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
