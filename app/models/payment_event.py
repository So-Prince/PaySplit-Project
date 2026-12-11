from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, Enum as SQLAlchemyEnum,
    ForeignKey, Index, Integer, String, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PaymentEventStatus(str, Enum):
    RECEIVED = "received"
    POSTED = "posted"
    IGNORED = "ignored"
    NEEDS_REVIEW = "needs_review"
    DUPLICATE = "duplicate"


class PaymentSettlementStatus(str, Enum):
    PENDING = "pending"
    SETTLED = "settled"
    FAILED = "failed"


class PaymentCategory(str, Enum):
    SALARY = "salary"
    OTHER = "other"
    UNKNOWN = "unknown"


class IncomingPaymentEvent(Base):
    """Verified provider event metadata. Raw payloads/signatures are never stored."""

    __tablename__ = "incoming_payment_events"
    __table_args__ = (
        UniqueConstraint(
            "provider_name", "event_reference",
            name="uq_incoming_payment_provider_event",
        ),
        CheckConstraint("amount_minor > 0", name="ck_incoming_payment_amount_positive"),
        CheckConstraint("length(currency_code) = 3", name="ck_incoming_payment_currency_length"),
        CheckConstraint(
            "processing_status IN "
            "('received', 'posted', 'ignored', 'needs_review', 'duplicate')",
            name="payment_event_status",
        ),
        Index("ix_incoming_payment_provider_reference", "provider_name", "payment_reference"),
        Index("ix_incoming_payment_status_received", "processing_status", "received_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_name: Mapped[str] = mapped_column(String(100), nullable=False)
    event_reference: Mapped[str] = mapped_column(String(150), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payment_reference: Mapped[str] = mapped_column(String(150), nullable=False)
    account_reference: Mapped[str] = mapped_column(String(150), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    settlement_status: Mapped[PaymentSettlementStatus] = mapped_column(
        SQLAlchemyEnum(
            PaymentSettlementStatus, name="payment_settlement_status",
            native_enum=False, create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ), nullable=False,
    )
    payment_category: Mapped[PaymentCategory] = mapped_column(
        SQLAlchemyEnum(
            PaymentCategory, name="payment_category",
            native_enum=False, create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ), nullable=False,
    )
    
    processing_status: Mapped[str] = mapped_column(
    String(12),
    default=PaymentEventStatus.RECEIVED,
    nullable=False,
)

    salary_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("salary_accounts.id", ondelete="RESTRICT"), nullable=True,
    )
    journal_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("journal_transactions.id", ondelete="RESTRICT"), nullable=True,
    )
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    processing_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False)
