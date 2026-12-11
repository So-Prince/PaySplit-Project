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
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PayoutTransferStatus(str, Enum):
    CREATED = "created"
    QUEUED = "queued"
    PROCESSING = "processing"
    PENDING = "pending"
    UNKNOWN = "unknown"
    SUCCESSFUL = "successful"
    FAILED = "failed"
    REVERSED = "reversed"


class PayoutAttemptStatus(str, Enum):
    STARTED = "started"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


class OutboxEventStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class PayoutTransfer(Base):
    """
    Durable external beneficiary payout instruction.

    Sensitive account numbers are never copied into this table. The
    beneficiary record remains the encrypted source of account details;
    this row stores only masked and immutable destination snapshots.
    """

    __tablename__ = "payout_transfers"

    __table_args__ = (
        UniqueConstraint("split_allocation_id", name="uq_payout_transfers_allocation"),
        UniqueConstraint("provider", "transfer_reference", name="uq_payout_transfers_provider_reference"),
        UniqueConstraint("provider", "provider_transfer_code", name="uq_payout_transfers_provider_code"),
        UniqueConstraint("provider", "idempotency_key", name="uq_payout_transfers_provider_idempotency"),
        UniqueConstraint("provider", "provider_reversal_reference", name="uq_payout_transfers_provider_reversal_reference"),
        CheckConstraint("amount_minor > 0", name="ck_payout_transfers_amount_positive"),
        CheckConstraint("provider_fee_minor >= 0", name="ck_payout_transfers_provider_fee_nonnegative"),
        CheckConstraint("length(currency_code) = 3", name="ck_payout_transfers_currency_length"),
        Index("ix_payout_transfers_user_created", "user_id", "created_at"),
        Index("ix_payout_transfers_status_created", "status", "created_at"),
        Index("ix_payout_transfers_provider_status", "provider", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    split_execution_id: Mapped[int] = mapped_column(
        ForeignKey("split_executions.id", ondelete="RESTRICT"), nullable=False
    )
    split_allocation_id: Mapped[int] = mapped_column(
        ForeignKey("split_allocations.id", ondelete="RESTRICT"), nullable=False
    )
    beneficiary_id: Mapped[int | None] = mapped_column(
        ForeignKey("beneficiaries.id", ondelete="SET NULL"), nullable=True
    )
    salary_receipt_transaction_id: Mapped[int] = mapped_column(
        ForeignKey("journal_transactions.id", ondelete="RESTRICT"), nullable=False
    )
    # Reservation journal is recorded when salary funds are moved into
    # Beneficiary Payable. The settlement journal is separate and is set
    # only after the provider confirms the transfer.
    reservation_journal_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("journal_transactions.id", ondelete="RESTRICT"), nullable=True
    )
    journal_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("journal_transactions.id", ondelete="RESTRICT"), nullable=True
    )
    provider_fee_journal_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("journal_transactions.id", ondelete="RESTRICT"), nullable=True
    )

    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    transfer_reference: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_transfer_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider_reversal_reference: Mapped[str | None] = mapped_column(String(150), nullable=True)
    provider_recipient_code: Mapped[str | None] = mapped_column(String(100), nullable=True)

    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider_fee_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)

    beneficiary_name_snapshot: Mapped[str] = mapped_column(String(150), nullable=False)
    account_name_snapshot: Mapped[str | None] = mapped_column(String(150), nullable=True)
    bank_name_snapshot: Mapped[str] = mapped_column(String(150), nullable=False)
    bank_code_snapshot: Mapped[str | None] = mapped_column(String(30), nullable=True)
    account_number_last4_snapshot: Mapped[str] = mapped_column(String(4), nullable=False)
    narration_snapshot: Mapped[str | None] = mapped_column(String(140), nullable=True)

    status: Mapped[PayoutTransferStatus] = mapped_column(
        SQLAlchemyEnum(
            PayoutTransferStatus,
            name="payout_transfer_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        default=PayoutTransferStatus.CREATED,
        nullable=False,
    )
    failure_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    failure_message: Mapped[str | None] = mapped_column(String(500), nullable=True)

    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class PayoutAttempt(Base):
    """Immutable audit record for one request made to a payout provider."""

    __tablename__ = "payout_attempts"

    __table_args__ = (
        UniqueConstraint("payout_transfer_id", "attempt_number", name="uq_payout_attempts_number"),
        UniqueConstraint("provider", "idempotency_key", name="uq_payout_attempts_provider_idempotency"),
        CheckConstraint("attempt_number > 0", name="ck_payout_attempts_number_positive"),
        Index("ix_payout_attempts_transfer_created", "payout_transfer_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payout_transfer_id: Mapped[int] = mapped_column(
        ForeignKey("payout_transfers.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[PayoutAttemptStatus] = mapped_column(
        SQLAlchemyEnum(
            PayoutAttemptStatus,
            name="payout_attempt_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        default=PayoutAttemptStatus.STARTED,
        nullable=False,
    )
    provider_transfer_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    request_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    response_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class PayoutProviderEvent(Base):
    """Deduplicated provider webhook receipt; raw PII payloads are not retained."""

    __tablename__ = "payout_provider_events"

    __table_args__ = (
        UniqueConstraint("provider", "provider_event_id", name="uq_payout_provider_events_event"),
        Index("ix_payout_provider_events_reference", "provider", "transfer_reference"),
        Index("ix_payout_provider_events_processing", "processing_status", "received_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(150), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    transfer_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    processing_status: Mapped[str] = mapped_column(String(20), default="received", nullable=False)
    processing_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OutboxEvent(Base):
    """Transactional outbox for reliable asynchronous payout processing."""

    __tablename__ = "outbox_events"

    __table_args__ = (
        UniqueConstraint("deduplication_key", name="uq_outbox_events_deduplication"),
        CheckConstraint("attempts >= 0", name="ck_outbox_events_attempts_nonnegative"),
        Index("ix_outbox_events_ready", "status", "available_at"),
        Index("ix_outbox_events_aggregate", "aggregate_type", "aggregate_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(50), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(100), nullable=False)
    deduplication_key: Mapped[str] = mapped_column(String(180), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[OutboxEventStatus] = mapped_column(
        SQLAlchemyEnum(
            OutboxEventStatus,
            name="outbox_event_status",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [item.value for item in enum],
        ),
        default=OutboxEventStatus.PENDING,
        nullable=False,
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
