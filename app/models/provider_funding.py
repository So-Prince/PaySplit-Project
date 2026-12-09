from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ProviderFundingTransfer(Base):
    """
    Audit record for an externally confirmed movement of pooled funds
    between a salary-collection provider and the PaySplit payout provider.

    This model records confirmed movements only. It does not initiate
    transfers or treat a request/webhook as proof of settlement.
    """

    __tablename__ = "provider_funding_transfers"

    __table_args__ = (
        UniqueConstraint(
            "idempotency_key",
            name="uq_provider_funding_transfers_idempotency",
        ),
        UniqueConstraint(
            "source_provider",
            "source_provider_reference",
            name="uq_provider_funding_transfers_source_reference",
        ),
        UniqueConstraint(
            "destination_provider",
            "destination_provider_reference",
            name="uq_provider_funding_transfers_destination_reference",
        ),
        UniqueConstraint(
            "journal_transaction_id",
            name="uq_provider_funding_transfers_journal",
        ),
        CheckConstraint("amount_minor > 0", name="ck_provider_funding_amount_positive"),
        CheckConstraint("length(currency_code) = 3", name="ck_provider_funding_currency_length"),
        CheckConstraint("source_provider <> destination_provider", name="ck_provider_funding_distinct_providers"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_provider: Mapped[str] = mapped_column(String(100), nullable=False)
    destination_provider: Mapped[str] = mapped_column(String(100), nullable=False)
    source_provider_reference: Mapped[str] = mapped_column(String(150), nullable=False)
    destination_provider_reference: Mapped[str | None] = mapped_column(String(150), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    journal_transaction_id: Mapped[int] = mapped_column(
        ForeignKey("journal_transactions.id", name="fk_provider_funding_journal", ondelete="RESTRICT"),
        nullable=False,
    )
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
